#!/usr/bin/env python3
"""
idx3cat - category and priority for a disclosure, from its title and ticker.

Pure: no I/O, no state, microseconds. Called from Store.append, which runs
after the alert has gone out, so nothing here sits between the bytes and the
popup.

Rules are DATA (RULES below) and are checked in order: the first match wins.
High-priority keywords come first on purpose, so an ad-proof notice about a
placement ("Bukti Iklan ... tanpa HMETD") still counts as a corporate action.
Edit the table, not the loop.
"""

TICKER2 = object()      # marker: matches a ticker of exactly two letters

# (category, priority, keywords). Keywords are matched case-insensitively as
# substrings of the title.
RULES = [
    ("scripless", "high", (
        "dematerialisasi", "surat kolektif saham", "konversi saham")),
    ("ownership", "high", (
        "laporan kepemilikan", "perubahan struktur pemegang saham",
        "perubahan pengendali", "pemegang saham pengendali")),
    ("concentration", "high", (
        "kepemilikan saham terkonsentrasi",)),      # start and "berakhirnya"
    ("corporate_action", "high", (
        "hmetd", "penambahan modal", "pembelian kembali", "buyback",
        "penawaran tender", "akuisisi", "penggabungan usaha", "peleburan",
        "pemisahan usaha", "usaha patungan", "refloat", "pkpu", "pailit",
        "divestasi")),
    ("exchange_query", "high", (
        "penjelasan atas permintaan penjelasan bursa",
        "penjelasan atas volatilitas", "penjelasan atas pemberitaan")),
    ("routine", "low", (
        "registrasi pemegang efek", "registrasi pemilik efek", "bukti iklan",
        "nilai aktiva bersih", "unit penyertaan", "structured warrant",
        "waran terstruktur", "saham hilang", "perubahan alamat",
        "aktivitas eksplorasi", "penggunaan dana", "eba-sp", "ebas-sp")),
    # structured-warrant issuers file under two-letter tickers (ZP, BQ, HD...)
    ("routine", "low", TICKER2),
    ("governance", "medium", (
        "rapat umum pemegang saham", "rups", "perubahan pengurus",
        "pengunduran diri", "direksi", "komisaris")),
    ("dividend", "medium", ("dividen",)),
    ("listing", "medium", (
        "pencatatan saham", "pencatatan efek bersifat ekuitas", "prospektus")),
    ("debt", "medium", (
        "obligasi", "sukuk", "bunga", "pemeringkatan", "jatuh tempo",
        "surat berharga negara", "surat utang negara")),
    ("company_update", "medium", (
        "laporan keuangan", "public expose", "siaran pers", "fakta material",
        "keterbukaan informasi")),
]
DEFAULT = ("other", "medium")

# What the ownership extractor treats as a "Laporan Kepemilikan" report.
# Narrower than category "ownership", which also covers e.g. "Perubahan
# Struktur Pemegang Saham" (no LK form behind it).
REPORT_TITLE = "laporan kepemilikan"
REPORT_URL = "/from_ksei/lk-"


def categorize(title, ticker):
    """Returns (category, priority). Pure, case-insensitive, first rule wins."""
    t = (title or "").lower()
    tk = (ticker or "").strip()
    for category, priority, keywords in RULES:
        if keywords is TICKER2:
            if len(tk) == 2 and tk.isalpha():
                return category, priority
        elif any(k in t for k in keywords):
            return category, priority
    return DEFAULT


def is_ownership_report(title, url):
    return (REPORT_TITLE in (title or "").lower()
            or REPORT_URL in (url or "").lower())
