#!/usr/bin/env python3
"""
test_cat.py - category + priority rules. Pure, no network, no display.

The table below is the spec's expected-results table, on real titles from the
dispatch log. Run:  python test_cat.py
"""

import time

import idx3cat

FAILED = []


def check(name, ok, detail=""):
    print("  %-62s %s" % (name, "PASS" if ok else "FAIL"))
    if not ok:
        FAILED.append(name)
        if detail:
            print("      " + str(detail))


print("category tests\n")

EXPECTED = [
    ("KKGI", "PENGUMUMAN PELAKSANAAN DEMATERIALISASI SURAT KOLEKTIF SAHAM",
     "scripless", "high"),
    ("CYBR", "LAPORAN KEPEMILIKAN ATAU SETIAP PERUBAHAN KEPEMILIKAN SAHAM "
     "PERUSAHAAN TERBUKA", "ownership", "high"),
    ("ASLI", "Perubahan Struktur Pemegang Saham", "ownership", "high"),
    ("SSMS", "Pengumuman Kepemilikan Saham Terkonsentrasi Tinggi",
     "concentration", "high"),
    ("MGLV", "Pengumuman Berakhirnya Kepemilikan Saham Terkonsentrasi Tinggi",
     "concentration", "high"),
    ("VIVA", "Penambahan modal tanpa HMETD - Pelunasan Utang",
     "corporate_action", "high"),
    ("APEX", "Penyampaian Bukti Iklan Informasi Penambahan Modal tanpa HMETD",
     "corporate_action", "high"),
    ("AUTO", "Pengumuman Penawaran Tender Sukarela oleh PT Astra International",
     "corporate_action", "high"),
    ("MSKY", "Permohonan Penundaan Kewajiban Pembayaran Utang (PKPU)",
     "corporate_action", "high"),
    ("BYAN", "Penjelasan atas Permintaan Penjelasan Bursa",
     "exchange_query", "high"),
    ("BUMI", "Penjelasan atas Pemberitaan Media Massa", "exchange_query", "high"),
    ("TPIA", "Laporan Bulanan Registrasi Pemegang Efek", "routine", "low"),
    ("BSML", "Penyampaian Bukti Iklan Panggilan RUPS", "routine", "low"),
    ("ZP", "Keterbukaan Informasi terkait Pelaksanaan WT", "routine", "low"),
    ("CPIN", "Saham Hilang", "routine", "low"),
    ("AMMN", "Pemberitahuan Rencana Rapat Umum Pemegang Saham Luar Biasa",
     "governance", "medium"),
    ("CSRA", "Pembagian dividen interim", "dividend", "medium"),
    ("MEDC", "Press Release MedcoEnergi Akuisisi 10% Hak Partisipasi",
     "corporate_action", "high"),
]
for ticker, title, cat, prio in EXPECTED:
    got = idx3cat.categorize(title, ticker)
    check("%s -> %s / %s" % (ticker, cat, prio), got == (cat, prio), got)
check("spec table passes %d/%d" % (len(EXPECTED), len(EXPECTED)),
      all(idx3cat.categorize(t, k) == (c, p) for k, t, c, p in EXPECTED))

print("\nfirst rule wins")
check("ownership beats a two-letter ticker",
      idx3cat.categorize("Laporan Kepemilikan Saham", "ZP") == ("ownership", "high"))
check("corporate action beats governance (HMETD in a RUPS notice)",
      idx3cat.categorize("RUPS persetujuan HMETD", "BBCA")
      == ("corporate_action", "high"))
check("routine keyword beats governance (bukti iklan RUPS)",
      idx3cat.categorize("Bukti Iklan RUPS", "BBCA") == ("routine", "low"))
check("scripless beats ownership",
      idx3cat.categorize("Dematerialisasi - Laporan Kepemilikan", "BBCA")
      == ("scripless", "high"))
check("a two-letter ticker beats the later medium rules",
      idx3cat.categorize("Pembagian dividen", "ZP") == ("routine", "low"))
check("a 4-letter ticker does not trip the two-letter rule",
      idx3cat.categorize("Pembagian dividen", "ZPAB") == ("dividend", "medium"))
check("matching is case-insensitive",
      idx3cat.categorize("pEnAmBaHaN mOdAl", "BBCA") == ("corporate_action", "high"))
check("no match falls to other / medium",
      idx3cat.categorize("Perubahan Anggaran Dasar", "SOFA") == ("other", "medium"))
check("None title and ticker do not raise",
      idx3cat.categorize(None, None) == ("other", "medium"))

print("\nownership report detection")
check("title marks a report",
      idx3cat.is_ownership_report("LAPORAN KEPEMILIKAN ATAU ...", ""))
check("KSEI LK url marks a report",
      idx3cat.is_ownership_report(
          "x", "https://www.idx.co.id/StaticData/ANNOUNCEMENTSTOCK/From_KSEI/LK-09102026-8858-00.pdf-0.pdf"))
check("Perubahan Struktur Pemegang Saham is not a report",
      not idx3cat.is_ownership_report("Perubahan Struktur Pemegang Saham",
                                      "https://www.idx.co.id/x/From_EREP/a.pdf"))

print("\ncost")
t0 = time.perf_counter()
for _ in range(10000):
    idx3cat.categorize("Penyampaian Bukti Iklan Panggilan RUPS", "BSML")
per = (time.perf_counter() - t0) / 10000 * 1e6
check("worst-ish title under 100 microseconds (%.1f us)" % per, per < 100)

print()
if FAILED:
    print("FAILED: %d" % len(FAILED))
    raise SystemExit(1)
print("all category tests passed")
