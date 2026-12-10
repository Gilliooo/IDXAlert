#!/usr/bin/env python3
"""
idx3dashwindow - the dashboard, laid out like JCIAlert's.

Three tabs: Alerts (every disclosure seen; matches by default, "Show
everything" adds the rejected ones with the reason), Status (the engine's own
numbers) and Actions (everything the tray menu does, as buttons).

Two layout rules, both learned the hard way in idx3options:
  1. The button bar is packed side="bottom" BEFORE the notebook, or an
     expanding notebook pushes it off the screen.
  2. Every Tk variable is created with master=root, or it binds to whichever
     Tk the alert popup made first and the widget shows the wrong value.
"""

import os

import idx3
import idx3dash

GEOMETRY = "1140x660"
MIN_SIZE = (820, 460)

# (heading, width, key). Time first, title last and widest: the eye scans down
# the narrow columns and only stops to read the one that matters.
COLUMNS = [("Time", 140, "seen_at"),
           ("Ticker", 70, "ticker"),
           ("Status", 80, "verdict"),
           ("Why / rule", 190, "reason"),
           ("Title", 640, "title")]

UNREAD_BG = "#fff4d6"          # a warm tint, not a colour that means "error"
UNREAD_FG = "#7a4b00"
REFRESH_MS = 2000

_open = {"win": None}


def status_text(w, now):
    return "\n".join("%-24s %s" % (k, v) for k, v in idx3dash.status_rows(w, now))


def open_window(get_watcher, actions=None):
    """Blocks until closed; the tray runs it on its own thread.

    `actions` -> {label: callable}, the tray's own menu items rendered as
    buttons. The window never reaches into the tray; the tray hands it the
    callables, so this module stays testable with none of them."""
    import tkinter as tk
    from tkinter import ttk
    import time
    import webbrowser

    if _open["win"] is not None:
        try:
            _open["win"].deiconify()
            _open["win"].lift()
            return
        except Exception:
            _open["win"] = None

    opened_path = os.path.join(idx3.DATA_DIR, "opened.json")
    opened = idx3dash.load_opened(opened_path)
    rows = []
    shown = []                       # parallel to the tree's rows
    cache = {"mtime": "unset"}
    sort = {"key": "seen_at", "desc": True}

    root = tk.Tk()
    _open["win"] = root
    root.title(idx3.APP + " - dashboard")
    root.geometry(GEOMETRY)
    try:
        root.minsize(*MIN_SIZE)
    except Exception:
        pass

    # ---- BUTTON BAR FIRST. See the module docstring.
    bar = tk.Frame(root)
    bar.pack(side="bottom", fill="x", padx=10, pady=8)
    status_line = tk.Label(bar, text="", anchor="w")
    status_line.pack(side="left", fill="x", expand=True)

    nb = ttk.Notebook(root)
    nb.pack(side="top", fill="both", expand=True, padx=10, pady=(10, 0))

    # ------------------------------------------------------------ Alerts tab
    ntab = tk.Frame(nb)
    nb.add(ntab, text="Alerts")

    controls = tk.Frame(ntab)
    controls.pack(fill="x", pady=(4, 6))

    tk.Label(controls, text="Search").pack(side="left")
    q = tk.StringVar(master=root, value="")
    tk.Entry(controls, textvariable=q, width=24).pack(side="left", padx=(4, 10))

    tk.Label(controls, text="Ticker").pack(side="left")
    tick = tk.StringVar(master=root, value="")
    tk.Entry(controls, textvariable=tick, width=8).pack(side="left", padx=(4, 10))

    tk.Label(controls, text="When").pack(side="left")
    period = tk.StringVar(master=root, value="All")
    ttk.Combobox(controls, textvariable=period, width=11,
                 values=idx3dash.PERIODS).pack(side="left", padx=(4, 10))

    every = tk.BooleanVar(master=root, value=False)
    tk.Checkbutton(controls, text="Show everything", variable=every).pack(
        side="left")
    unread = tk.BooleanVar(master=root, value=False)
    tk.Checkbutton(controls, text="Unopened only", variable=unread).pack(
        side="left")

    # ---- table + scrollbar, in their own frame so the bar hugs the table
    holder = tk.Frame(ntab)
    holder.pack(fill="both", expand=True)
    tree = ttk.Treeview(holder, columns=[c[2] for c in COLUMNS],
                        show="headings", selectmode="browse")
    yscroll = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=yscroll.set)
    yscroll.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)

    # Unopened rows are tinted rather than bolded: a colour survives being
    # glanced at sideways, and the row is still perfectly readable once read.
    try:
        tree.tag_configure("unread", background=UNREAD_BG, foreground=UNREAD_FG)
    except Exception:
        pass

    def sort_by(key):
        def handler():
            sort["desc"] = (not sort["desc"]) if sort["key"] == key else False
            sort["key"] = key
            redraw()
        return handler

    def heading_text(head, key):
        # The arrow is on the column being sorted and nowhere else.
        if sort["key"] != key:
            return head
        return head + ("  v" if sort["desc"] else "  ^")

    for head, width, key in COLUMNS:
        tree.heading(key, text=head, command=sort_by(key))
        tree.column(key, width=width, anchor="w")

    why_line = tk.Label(ntab, text="", anchor="w")
    why_line.pack(fill="x", pady=(4, 0))

    def redraw():
        del shown[:]
        kids = tree.get_children()
        if kids:
            tree.delete(*kids)      # one call: deleting inside the loop over
                                    # get_children() leaves half a table
        chosen = idx3dash.filter_rows(
            rows, show_all=bool(every.get()), text=q.get(), ticker=tick.get(),
            period=period.get(), unread_only=bool(unread.get()), opened=opened)
        chosen = idx3dash.sort_rows(chosen, sort["key"], sort["desc"])
        capped = len(chosen) > idx3dash.DRAW_LIMIT
        chosen = chosen[:idx3dash.DRAW_LIMIT]
        for row in chosen:
            url = row["url"]
            tags = ("unread",) if url and url not in opened else ()
            tree.insert("", "end", tags=tags,
                        values=[row[key] for _h, _w, key in COLUMNS])
            shown.append(row)
        for head, _w, key in COLUMNS:
            tree.heading(key, text=heading_text(head, key), command=sort_by(key))
        s = idx3dash.summary(rows)
        new = sum(1 for r in chosen if r["url"] and r["url"] not in opened)
        status_line.config(
            text=("showing %s%d of %d disclosures - %d unopened, %d alerted, "
                  "%d not, %d tickers"
                  % ("the first " if capped else "", len(chosen), s["total"],
                     new, s["alerts"], s["rejected"], s["tickers"]))
                 + ("  -  narrow the filter to see the rest" if capped else ""))
        why = idx3dash.why_summary(chosen if every.get() else rows)
        why_line.config(text="not alerted: " + ", ".join(
            "%dx %s" % (n, reason) for reason, n in why) if why else "")

    def reload(force=False):
        path = idx3.disclosures_path()
        try:
            m = os.path.getmtime(path)
        except OSError:
            m = None
        if force or m != cache["mtime"]:
            cache["mtime"] = m
            rows[:] = idx3dash.load(path)
            redraw()

    for var in (q, tick, period, every, unread):
        var.trace_add("write", lambda *_a: redraw())

    def open_selected(_event=None):
        sel = tree.selection()
        if not sel:
            return
        try:
            i = tree.get_children().index(sel[0])
        except (ValueError, AttributeError):
            return
        if not (0 <= i < len(shown)):
            return
        url = shown[i]["url"]
        if not idx3dash.safe_url(url):
            return
        webbrowser.open(url)
        # Mark read AFTER opening, and persist at once: the process can be
        # killed from the tray at any moment.
        opened[url] = shown[i]["seen_at"]
        idx3dash.save_opened(opened_path, opened)
        redraw()

    tree.bind("<Double-1>", open_selected)
    tree.bind("<Return>", open_selected)

    # ------------------------------------------------------------ Status tab
    stab = tk.Frame(nb)
    nb.add(stab, text="Status")
    stext = tk.Text(stab, height=20)
    stext.pack(fill="both", expand=True, pady=4)

    def redraw_status():
        try:
            w = get_watcher()
            stext.delete("1.0", "end")
            stext.insert("1.0", "starting" if w is None
                         else status_text(w, time.time()))
        except Exception:
            pass

    # ----------------------------------------------------------- Actions tab
    # Everything the tray menu does. The tray is a 16-pixel target behind a
    # chevron; this is not.
    atab = tk.Frame(nb)
    nb.add(atab, text="Actions")
    tk.Label(atab, text="Everything the tray menu can do:", anchor="w").pack(
        fill="x", pady=(6, 4))

    def wrap(fn):
        def handler():
            try:
                fn()
            except Exception as exc:
                status_line.config(text="that failed: %s" % exc)
                return
            reload(force=True)
            redraw_status()
        return handler

    for label, fn in (actions or {}).items():
        tk.Button(atab, text=label, command=wrap(fn), width=28).pack(
            anchor="w", pady=2)

    # --------------------------------------------------------------- buttons
    def close():
        _open["win"] = None
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    tk.Button(bar, text="Close", command=close).pack(side="right", padx=4)

    def do_refresh():
        reload(force=True)
        redraw_status()

    tk.Button(bar, text="Refresh", command=do_refresh).pack(side="right")
    tk.Button(bar, text="Open PDF", command=open_selected).pack(side="right",
                                                                padx=4)

    def mark_all_read():
        for r in shown:
            if r["url"]:
                opened[r["url"]] = r["seen_at"]
        idx3dash.save_opened(opened_path, opened)
        redraw()

    tk.Button(bar, text="Mark all opened", command=mark_all_read).pack(
        side="right", padx=4)

    def tick_loop():
        try:
            reload()
            redraw_status()
        finally:
            root.after(REFRESH_MS, tick_loop)

    reload(force=True)
    redraw_status()
    root.after(REFRESH_MS, tick_loop)
    root.mainloop()
    _open["win"] = None
