import datetime as dt
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from qs import db, engine, exports, reviews, seed  # noqa: E402

AS_OF = dt.date(2026, 12, 21)


def test_state_survives_restart_with_network_blocked(tmp_path, monkeypatch):
    """Simulates 'disconnect the network, restart, repeat the cases'. Any socket use would fail the test."""
    def no_net(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket.socket, "connect", no_net)

    path = str(tmp_path / "qs.db")
    c1 = db.connect(path)
    seed.base(c1)
    seed.step_add_onprem_evidence(c1)
    seed.step_approve(c1)
    before = engine.evaluate(c1, "A17", "key_establishment", AS_OF)
    c1.close()

    c2 = db.connect(path)  # "restart"
    after = engine.evaluate(c2, "A17", "key_establishment", AS_OF)
    assert after["decision"]["state"] == "approved"
    assert after["fingerprint"] == before["fingerprint"]
    assert len(reviews.history(c2)) == 1
    assert db.search_passages(c2, "on-premises 6.2")


def test_import_reports_duplicates_missing_and_unknown(tmp_path):
    c = db.connect(":memory:")
    csv_text = ("id,name,vendor,product,version,purposes,surprise\n"
                "B1,One,V,P,1.0,key_establishment|digital_signature,x\n"
                "B1,Dup,V,P,1.0,key_establishment,x\n"
                "B2,,V,P,1.0,key_establishment,x\n")
    r = exports.import_assets(c, csv_text.encode(), "csv")
    assert r["added"] == ["B1"] and r["duplicates_in_file"] == ["B1"]
    assert r["missing_fields"] == [{"id": "B2", "missing": ["name"]}]
    assert "surprise" in r["unknown_columns"]
    assert engine.get_asset(c, "B1")["purposes"] == ["key_establishment", "digital_signature"]


def test_import_rejects_oversize_and_garbage():
    c = db.connect(":memory:")
    with pytest.raises(ValueError):
        exports.import_assets(c, b"x" * (exports.MAX_BYTES + 1), "csv")
    with pytest.raises(ValueError):
        exports.import_assets(c, b"{not json", "json")
    with pytest.raises(ValueError):
        exports.import_assets(c, b'{"a": 1}', "json")


def test_manual_asset_with_no_documents_is_unverified_not_error():
    c = db.connect(":memory:")
    db.upsert_asset(c, {"id": "M1", "name": "Manual", "vendor": "V", "product": "P", "version": "1.0",
                        "purposes": ["key_establishment"]})
    e = engine.evaluate(c, "M1", "key_establishment", AS_OF)
    assert e["documentation"]["status"] == "unverified" and e["documentation"]["gap"] == "no_evidence"
