"""The price-watch parsers against the operators' real pages as fetched 2026-10-21 (tests/fixtures/prices/,
already stripped to text exactly as check_prices.text() produces). If an operator redesigns, the daily job
alerts; these tests pin the parsers against the known-good layout. Run: python3 -m pytest tests/"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import check_prices as cp

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "prices")


def fx(name):
    return open(os.path.join(FIX, name + ".txt"), encoding="utf-8").read()


class Parsers(unittest.TestCase):
    def test_carreiros(self):
        self.assertEqual(cp.carreiros(fx("carreiros")),
                         {"sled_1": "30", "sled_2": "40", "sled_3": "60", "days_hours": "Mon-Sat 09:00-18:00"})

    def test_cablecar(self):
        self.assertEqual(cp.cablecar(fx("cablecar")), {"return": "22", "one_way": "16"})

    def test_montepalace(self):
        self.assertEqual(cp.montepalace(fx("montepalace")), {"adult": "18"})

    def test_gardencable(self):
        self.assertEqual(cp.gardencable(fx("gardencable")),
                         {"one_way": "11", "round": "16", "combo_one_way": "19", "combo_round": "24"})

    def test_hfbus(self):
        got = cp.hfbus(fx("hfbus"))
        # new service from 1 Dec 2026 (fixture fetched 2026-11-30)
        self.assertEqual(got["adult"], "12,00/20,00")
        self.assertEqual(got["child"], "6,00/12,00")
        self.assertEqual(got["double"], "20,00/35,00")
        self.assertEqual(got["family5"], "50,00/90,00")
        self.assertEqual(got["shuttle"], "2,00")
        self.assertEqual(got["teleferico_up"], "06h00,09h00,10h40")
        self.assertEqual(got["summit_arr"], "06h45,10h00,11h40")
        self.assertEqual(got["summit_dep"], "08h30,11h50,14h15")
        self.assertEqual(got["shuttle_hours"], "06h40-08h30-09h50-14h15")

    def test_redesign_is_detected(self):
        self.assertIsNone(cp.carreiros("a page without the price cards"))


if __name__ == "__main__":
    unittest.main()
