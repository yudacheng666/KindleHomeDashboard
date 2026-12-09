import tempfile
import unittest
from dashboard.finance import Finance


class FinanceTests(unittest.TestCase):
    def test_history_and_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Finance(directory)
            a = f.add_item(f.add_category("asset", "Example cash"), "Account A")
            d = f.add_item(f.add_category("liability", "Example loan"), "Loan A")
            f.set_balance(a, "2026-01-01", 10000)
            f.set_balance(a, "2026-02-01", 12000)
            f.set_balance(d, "2026-01-01", 3000)
            self.assertEqual(f.net_worth("2026-01-31")["net_worth"], 7000)
            self.assertEqual(Finance(directory).net_worth("2026-02-28")["net_worth"], 9000)
            self.assertEqual(f.net_worth("2025-12-31")["net_worth"], 0)

    def test_budget_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Finance(directory)
            c = f.add_category("expense", "Example expense")
            f.set_budget(c, "2026-01", 5000)
            f.add_flow(c, "2026-01-31", 2000)
            f.add_flow(c, "2026-02-01", 1000)
            self.assertEqual(f.monthly_report("2026-01")[0]["actual"], 2000)
            self.assertEqual(f.monthly_report("2026-01")[0]["budget"], 5000)
            for invalid in (-1, 1.2, True):
                with self.assertRaises(ValueError):
                    f.set_budget(c, "2026-01", invalid)
            with self.assertRaises(ValueError):
                f.add_item(c, "Invalid")
            with self.assertRaises(ValueError):
                f.add_flow(c, "2026-02-30", 100)
