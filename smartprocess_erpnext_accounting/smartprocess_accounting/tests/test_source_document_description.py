"""Pure description contract; no site or accounting fixtures."""
import ast
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
import unittest

path = Path(__file__).resolve().parents[1] / "source_document_query.py"
tree = ast.parse(path.read_text())
nodes = [n for n in tree.body if isinstance(n, ast.Assign) or isinstance(n, ast.FunctionDef) and n.name == "describe"]
namespace = {"Decimal": Decimal}
exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
describe = namespace["describe"]

class TestDescription(unittest.TestCase):
    def test_directions_and_currency(self):
        row = {"debit_party": "CU-1", "debit_party_type": "Customer", "debit_account_currency": "IRR",
               "debit_amount": "123345000000", "credit_party": "CU-2", "credit_party_type": "Customer",
               "credit_account_currency": "USD", "credit_amount": "714.1700"}
        title = lambda kind, name: {"CU-1": "امیر", "CU-2": "محمد"}[name]
        for operation, expected in [("Transfer", "انتقال به امیر - 123,345,000,000 ریال"),
                                    ("Payment", "پرداخت به امیر - 123,345,000,000 ریال"),
                                    ("Receipt", "دریافت از محمد - 714.17 دلار")]:
            self.assertEqual(describe(SimpleNamespace(operation_type=operation), [row], title)[0], expected)

    def test_mixed_currency_and_parties(self):
        rows = [{"debit_party": name, "debit_party_type": "Customer", "debit_account_currency": currency,
                 "debit_amount": amount} for name, currency, amount in [("A", "IRR", "1000"), ("B", "USD", "2.50"), ("A", "IRR", "2000")]]
        text, names = describe(SimpleNamespace(operation_type="Transfer"), rows, lambda kind, name: name)
        self.assertEqual(text, "انتقال به A و 1 طرف دیگر - 3,000 ریال / 2.5 دلار")
        self.assertEqual(names, ["A", "B"])

if __name__ == "__main__":
    unittest.main()
