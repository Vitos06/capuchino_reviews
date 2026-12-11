"""No database needed: safe, pure PDF-rendering tests."""

from datetime import date, datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo
import unittest

import analytics
from printable_report import make_pdf, report_filename


class PrintableReportTests(unittest.TestCase):
    def setUp(self):
        self.period = analytics.Period(date(2026, 11, 1), date(2026, 12, 1), "Период")

    def test_empty_report(self):
        pdf = make_pdf([], self.period)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 8000)
        self.assertEqual(report_filename(self.period), "capuchino_reviews_20261101_20261130.pdf")

    def test_cyrillic_multiline_and_markup(self):
        rows = [dict(id=1, source="2gis", rating=5, branch_name='Капучино <Центр>',
                     branch_address="Волгоград", author="Иван & Оля",
                     received_at=datetime(2026, 11, 3, 10, 22, tzinfo=ZoneInfo("Europe/Moscow")),
                     text="Спасибо!\nОчень вкусный кофе <3 & выпечка. " * 25,
                     text_truncated=True, text_full=None, status="answered",
                     is_negative=False, reply_text="Благодарим за добрые слова!")]
        pdf = make_pdf(rows, self.period)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 9000)

    def test_many_reviews_multipage(self):
        rows = [dict(id=i, source="yandex", rating=3, branch_name="Филиал А",
                     received_at=datetime(2026, 11, 2, 8, 0, tzinfo=ZoneInfo("Europe/Moscow")),
                     text=("Очень длинный отзыв об обслуживании и качестве блюд. " * 15),
                     text_truncated=False, text_full=None, status="new",
                     is_negative=True, reply_text=None) for i in range(80)]
        pdf = make_pdf(rows, self.period)
        self.assertGreater(len(pdf), 15000)
        self.assertTrue(pdf.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
