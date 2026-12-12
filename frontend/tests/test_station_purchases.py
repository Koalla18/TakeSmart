"""Offline regression tests. No Apple account, Mac helper or connected phone needed."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "public" / "station"))
import takesmart_station as station


class Purchases(unittest.TestCase):
    def setUp(self):
        for target in ("log", "StoreTools.enrich", "find_tool"):
            mock = patch("takesmart_station." + target, return_value=None)
            mock.start()
            self.addCleanup(mock.stop)
        self.mac = station.Station(station.Config())
        self.mac.update_apple({"email": "ab***@example.com", "logged_in": True})
        self.apps = [{"name": f"App {i}", "bundleID": f"test.app{i}", "id": i + 100000,
                      "platforms": ["iphone"] if i < 376 else ["macos"]} for i in range(384)]
        self.fail = None
        self.run = patch("takesmart_station.run", side_effect=self.fetch)
        self.run.start()
        self.addCleanup(self.run.stop)

    def fetch(self, args, **kwargs):
        page = int(args[args.index("-p") + 1])
        if self.fail == page:
            return 1, "", "offline"
        rows = self.apps[(page-1)*100:page*100]
        return 0, json.dumps(dict(totalCount=len(self.apps), page=page, apps=rows)), ""

    def test_four_pages(self):
        self.mac.refresh_purchases()
        s = self.mac.snapshot()
        self.assertEqual((len(s["purchases"]), len(s["excluded"])), (376, 8))
        self.assertEqual(s["excluded"][0]["id"], 100376)
        self.assertEqual(s["excluded"][0]["reason"], "Другая платформа")

    def test_older_purchases_and_diagnostics(self):
        self.apps[0]["platforms"] = "iPhone"
        self.apps[1].pop("platforms")
        self.apps[2]["platforms"] = ["unknown"]
        self.apps[3]["platforms"] = ["ipad", "iphone"]
        self.apps[4].pop("bundleID")
        self.apps[5]["bundleID"] = "test.app1"
        skip = []
        result = self.mac.store.purchases(skip)
        self.assertEqual(len(result), 374)
        self.assertEqual([x["reason"] for x in skip[:2]], ["Нет Bundle ID", "Повторный Bundle ID"])

    def test_partial_list_is_never_published(self):
        self.mac.refresh_purchases()
        for page in (1, 3):
            self.fail = page
            self.mac.refresh_purchases()
            self.assertFalse(self.mac.state["purchases"])
            self.assertIn(str(page), self.mac.state["purchase_error"])
            self.assertFalse(self.mac.state["purchases_loading"])

    def test_result_after_account_change_is_discarded(self):
        def switch(excluded):
            self.mac.update_apple({"logged_in": False})
            return [{"bundle_id": "test.app"}]
        self.mac.store.purchases = switch
        self.mac.refresh_purchases()
        self.assertIsNone(self.mac.state["purchases"])
        self.assertEqual(self.mac.state["excluded"], [])


if __name__ == "__main__":
    unittest.main()
