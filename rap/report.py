"""Laporan bukti pemulihan (HTML). Semua nilai di-escape karena berasal dari data klien."""
from datetime import datetime, timezone
from html import escape

from .i18n import _, lang, message


def ts(v):
    return datetime.fromtimestamp(v, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if v else "-"


def render(reports):
    clean = [r for r in reports if r["verdict"] == "LULUS"]
    best = max(clean, key=lambda r: r["backup_time"]) if clean else None
    e = lambda v: escape(str(v))
    parts = [f"<!DOCTYPE html><html lang={lang.get()}><meta charset=utf-8><title>{_('Bukti pemulihan')}</title>",
             "<style>body{font:16px system-ui;max-width:850px;margin:2rem auto;padding:0 1rem;color:#1b2430}"
             "table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ccd3da;padding:.4rem;text-align:left}"
             ".LULUS{color:#17693b}.CURIGA{color:#8a5300}.GAGAL{color:#ad1f1f}</style>" + f"<h1>{_('Bukti pemulihan')}</h1>",
             f"<p><b>{_('Titik pulih yang disarankan:')}</b> {e(best['id'] + ', ' + ts(best['backup_time'])) if best else _('tidak ada')}</p>"]
    for r in reports:
        parts.append(f"<h2>{e(r['id'])}: <span class={e(r['verdict'])}>{e(_(r['verdict']))}</span></h2>"
                     "<p>" + _("Klien {client}. Backup {backup}, diuji {tested}. Waktu pulih {rto} detik (target {target}).", client=e(r["client"]),
                               backup=ts(r["backup_time"]), tested=ts(r["tested_at"]), rto=e(r["rto_seconds"]), target=e(r["rto_target"])) + "</p>")
        if r["problems"] or r["signals"]:
            parts.append("<ul>" + "".join(f"<li>{e(message(x))}</li>" for x in r["problems"] + r["signals"]) + "</ul>")
        parts.append("<table><tr>" + _("<th>Pemeriksaan<th>Harapan<th>Hasil") + "</tr>" + "".join(
            f"<tr><td>{e(message(c['name']))}<td>{e(message(c['expect']))}<td>{e(c['got'])}</tr>" for c in r["checks"]) + "</table>")
    parts.append("<p>" + _("LULUS berarti data pulih dan tidak ada sinyal yang dikenal, bukan jaminan bebas malware.") + "</p></html>")
    return "".join(parts)
