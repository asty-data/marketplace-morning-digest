"""Юнит-тесты бизнес-правил и автоматической проверки ошибок AI."""

from __future__ import annotations

import unittest
from pathlib import Path

from src.analyzer import analyze_records, load_csv, render_fallback_digest
from src.config import RulesConfig
from src.verifier import verify_digest

SAMPLE_CSV = Path(__file__).resolve().parent.parent / "data" / "sales_sample.csv"


class TestPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = RulesConfig()
        self.analysis = analyze_records(load_csv(SAMPLE_CSV), self.rules)
        self.by_sku = {item["sku"]: item for item in self.analysis["items"]}

    def test_sample_counts_and_signals(self) -> None:
        counts = self.analysis["summary"]["counts"]
        self.assertEqual(counts["total"], 12)
        self.assertEqual(counts["critical"], 4)
        self.assertEqual(counts["warning"], 3)
        self.assertEqual(counts["opportunity"], 1)
        self.assertEqual(counts["ok"], 4)

        # Комбинированный сигнал: высокий ДРР + критически низкий остаток
        mug = self.by_sku["MUG-12"]
        self.assertEqual(mug["severity"], "critical")
        self.assertIn("oos_and_ad_burn", mug["signals"])
        self.assertAlmostEqual(mug["drr_pct"], 24.2, places=1)
        self.assertAlmostEqual(mug["days_left"], 2.2, places=1)

        # Просадка заказов + рост ДРР
        lamp = self.by_sku["LAMP-01"]
        self.assertEqual(lamp["severity"], "critical")
        self.assertIn("drop_critical", lamp["signals"])
        self.assertIn("drr_warning", lamp["signals"])

        # Точка роста
        towel = self.by_sku["TOWEL-03"]
        self.assertEqual(towel["severity"], "opportunity")
        self.assertIn("growth_opportunity", towel["signals"])

    def test_verifier_accepts_valid_digest(self) -> None:
        digest = render_fallback_digest(self.analysis)
        res = verify_digest(digest, self.analysis, self.rules)
        self.assertTrue(res.ok, f"Ожидали прохождение проверки, получили ошибки: {res.errors}")
        self.assertGreaterEqual(res.checked_skus, 7)

    def test_verifier_catches_hallucinated_number(self) -> None:
        broken = render_fallback_digest(self.analysis).replace("24.2%", "11.5%")
        res = verify_digest(broken, self.analysis, self.rules)
        self.assertFalse(res.ok)
        self.assertTrue(any("MUG-12" in e and "11.5%" in e for e in res.errors))

    def test_verifier_catches_missing_critical_sku(self) -> None:
        lines = [
            line for line in render_fallback_digest(self.analysis).splitlines()
            if "DIFFUSER-07" not in line
        ]
        res = verify_digest("\n".join(lines), self.analysis, self.rules)
        self.assertFalse(res.ok)
        self.assertTrue(any("DIFFUSER-07" in e for e in res.errors))

    def test_verifier_catches_invented_sku(self) -> None:
        broken = render_fallback_digest(self.analysis) + "\n• <code>CHAIR-99</code> Стул — ДРР 30%."
        res = verify_digest(broken, self.analysis, self.rules)
        self.assertFalse(res.ok)
        self.assertTrue(any("CHAIR-99" in e for e in res.errors))

    def test_verifier_checks_multiline_sku_block(self) -> None:
        multiline = (
            render_fallback_digest(self.analysis)
            + "\n\n<code>MUG-12</code> · Кружка керамическая\nЗапас всего на 9,5 дня."
        )
        res = verify_digest(multiline, self.analysis, self.rules)
        self.assertFalse(res.ok)
        self.assertTrue(any("MUG-12" in e and "9,5 дня" in e for e in res.errors))


if __name__ == "__main__":
    unittest.main()
