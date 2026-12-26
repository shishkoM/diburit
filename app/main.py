"""דיבורית: דיבורית בלוטוס לטלפון, עם קול ברמקול ובמיקרופון של המחשב."""
import collections
import json
import logging
import faulthandler
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from logging.handlers import RotatingFileHandler
from tkinter import BooleanVar, Entry, Menu, StringVar, TclError, Text, filedialog, messagebox, ttk

import customtkinter as ctk
from PIL import Image

import diag
import hotkey
import install
import recorder
import ringer
import setup_bridge
import tray
import updater
from calls_view import CallsView, length
from contacts import ContactBook, norm, outline, parse_vcards
from phone_backend import FAILED, REASONS, Phone, base_dir, clean_number, find_number, mac_from_id
import popup
from popup import CallPopup

APP_TITLE = install.NAME
DATA = install.home() if getattr(sys, "frozen", False) else base_dir()
LOG_PATH = os.path.join(DATA, "log.txt")
CONTACTS_PATH = os.path.join(DATA, "contacts.json")
SETTINGS_PATH = os.path.join(DATA, "settings.json")
ICON_PATH = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "bridge", "app.ico")
ANNOUNCE = (("off", "רק צלצול, בלי הקראה"),
            ("once", "להקריא פעם אחת, ואז צלצול"),
            ("always", "להקריא שוב ושוב, במקום צלצול"))
FROM_FILE = "קובץ מהמחשב…"
AUTO_WAIT = 5000            # מילישניות בין חיפוש לחיפוש של טלפון מוכר
RESCAN_WAIT = 10000         # וכשהטלפון המוכר לא נמצא ברשימה בכלל, למשל כשהבלוטוס עוד לא עלה
FRESH_EVERY = 6             # כל כמה ניסיונות להתחיל מחדש לגמרי, כמו בפתיחת התוכנה
SCAN_LIMIT = 30000          # חיפוש ברקע ש-Windows לא ענה לו
AUTO_LIMIT = 150000         # ניסיון ברקע ש-Windows לא ענה לו
KEY_GAPS = {"מהיר": .3, "רגיל": .6, "איטי": 1.0}      # שניות בין הקשה להקשה בזמן שיחה
KEEP_KEYS = {"להסיר": False, "להשאיר": True}           # מה קורה להקשות אחרי ניתוק
SAVE_AGAIN = 3000           # כשהכונן מנותק: כל כמה זמן לנסות לשמור שוב
CHECK_EVERY = 60000         # כל כמה זמן לבדוק אם יצאה גרסה חדשה
LOST_WAIT = 12000           # כמה לחכות שהטלפון יחזור לבד לפני שמתחברים אליו מחדש

log = logging.getLogger("BTPhone")
log.setLevel(logging.DEBUG)


class DriveLog(RotatingFileHandler):
    """כשהכונן של התוכנה מנותק השורות מחכות בזיכרון, ונכתבות כשהוא חוזר."""
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.waiting = collections.deque(maxlen=5000)

    def emit(self, record):
        if self.waiting and os.path.isdir(os.path.dirname(self.baseFilename)):
            old = list(self.waiting)
            self.waiting.clear()
            for r in old:
                super().emit(r)
        super().emit(record)

    def handleError(self, record):
        self.waiting.append(record)
        stream, self.stream = self.stream, None     # נפתח מחדש בשורה הבאה
        try:
            if stream:
                stream.close()
        except (OSError, ValueError):
            pass


_h = DriveLog(LOG_PATH, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
_h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
log.addHandler(_h)
CRASH_PATH = os.path.join(DATA, "crash.txt")


def _watch_crashes():
    """כל קריסה נרשמת ביומן, גם כזו שסוגרת את התוכנה בבת אחת."""
    def record(kind, value, tb, where="main"):
        log.error("unhandled (%s)", where, exc_info=(kind, value, tb))
    sys.excepthook = record
    threading.excepthook = lambda a: record(a.exc_type, a.exc_value, a.exc_traceback, a.thread.name if a.thread else "?")
    try:
        if os.path.exists(CRASH_PATH):
            with open(CRASH_PATH, encoding="utf-8", errors="replace") as fh:
                old = fh.read().strip()
            log.error("the last run did not close normally%s", "\n" + old if old else "")
        fh = open(CRASH_PATH, "w", encoding="utf-8")
        faulthandler.enable(fh)
        return fh
    except OSError as exc:
        log.warning("crash file: %s", exc)


def _closed_normally(fh):
    if fh:
        faulthandler.disable()
        fh.close()
        try:
            os.remove(CRASH_PATH)
        except OSError:
            pass

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")

# כל צבע: (בהיר, כהה). הספרייה מחליפה ביניהם לבד
C_BG      = ("#e6ecf5", "#0c0f1a")
C_PANEL   = ("#ffffff", "#131829")
C_CARD    = ("#f2f5fa", "#1a2035")
C_BORDER  = ("#c9d3e3", "#252d4a")
C_ACCENT  = ("#2563eb", "#4f8ef7")
C_GREEN   = ("#15803d", "#22c55e")
C_RED     = ("#dc2626", "#ef4444")
C_AMBER   = ("#b45309", "#f59e0b")
C_TEXT    = ("#1a2338", "#dde3f0")
C_SUBTEXT = ("#56657f", "#7a8ba8")
C_BTN     = ("#dde5f1", "#1e2a45")
C_BTN_HOV = ("#c8d5e9", "#2a3a5e")
C_BLUE_HOV = ("#1d4ed8", "#2563eb")
# כפתורים צבעוניים, עם כיתוב בהיר בשני המצבים
C_YES, C_YES_HOV   = ("#15803d", "#14532d"), ("#166534", "#22c55e")
C_CALL, C_CALL_HOV = ("#2563eb", "#1e3a5f"), ("#1d4ed8", "#4f8ef7")
C_END, C_END_HOV   = ("#dc2626", "#7f1d1d"), ("#b91c1c", "#ef4444")
C_HELD, C_HELD_HOV = ("#b45309", "#5b3a0a"), ("#92400e", "#7c4f0e")
C_NEW     = ("#15803d", "#15803d")
C_FLASH   = ("#fde7bd", "#4a3008")      # רקע מהבהב, שהכיתוב הכתום נקרא עליו
STRONG    = (C_ACCENT, C_YES, C_CALL, C_END, C_HELD, C_NEW)
THEMES    = {"כהה": "dark", "בהיר": "light"}


class Button(ctk.CTkButton):
    """כפתור שצבע הכיתוב שלו מתאים לרקע, גם כשהרקע מתחלף."""
    def __init__(self, *args, **kw):
        kw.setdefault("text_color", self.ink(kw.get("fg_color")))
        super().__init__(*args, **kw)

    @staticmethod
    def ink(back):
        return ("#ffffff" if back in STRONG else C_TEXT[0], "#DCE4EE")

    def configure(self, *args, **kw):
        if "fg_color" in kw:
            kw.setdefault("text_color", self.ink(kw["fg_color"]))
        super().configure(*args, **kw)


def shade(color):
    """הצבע שמתאים למצב הנוכחי, בשביל מה שהספרייה לא צובעת בעצמה."""
    return color[ctk.get_appearance_mode() == "Dark"]


FONT_HE     = "Segoe UI"
FONT_LABEL  = (FONT_HE, 11)
FONT_TITLE  = (FONT_HE, 12, "bold")
FONT_BIG    = (FONT_HE, 24, "bold")
FONT_STATUS = (FONT_HE, 12)
FONT_DIAL   = ("Consolas", 20)



class BTPhoneApp(ctk.CTk):

    def __init__(self, hidden=False):
        _use_theme()
        super().__init__()
        if hidden:
            self.withdraw()
        self.title(APP_TITLE)
        self.geometry("1180x780")
        self.minsize(1000, 740)
        self.resizable(True, True)
        self.configure(fg_color=C_BG)
        self.iconbitmap(ICON_PATH)

        self._eq     = queue.Queue()
        self._phone  = Phone(self._eq)

        self._devices  = []
        self._dev_rows = []
        self._busy     = ""         # "connect" / "dial" / "setup" בזמן פעולה
        self._next     = None       # טלפון שעוברים אליו אחרי שהנוכחי ישתחרר
        self._book     = ContactBook(CONTACTS_PATH)
        self._settings = self._load_settings()
        self._phone.key_gap = KEY_GAPS.get(self._settings["key_speed"], KEY_GAPS["רגיל"])
        self._ringer   = ringer.Ringer(os.path.dirname(SETTINGS_PATH), self._settings, self.after,
                                       lambda f: self._eq.put(("do", f)))
        self._options_win = None    # חלון ההגדרות. לא _options: זה שם פנימי של tkinter, ודריסה שלו מפילה כל הודעה
        self._rows     = {}
        self._auto     = True       # להתחבר לבד לטלפון מוכר. "נתק" מכבה
        self._auto_now = False      # הניסיון הנוכחי הוא ניסיון שקט ברקע
        self._auto_job = None
        self._auto_i   = 0
        self._quiet_scan = False    # סריקה חוזרת ברקע
        self._auto_fails = 0
        self._lost_job = None
        self._call     = None
        self._stuck    = False      # הקול לא עבר למחשב בשיחה הזאת
        self._other    = None       # שיחה שנייה: {"state": "on" מצלצלת / "held" בהמתנה / "joined" בוועידה, "number"}
        self._unsaved  = False      # ההגדרות מחכות לשמירה
        self._save_told = False
        self._scans    = 0          # חיפושים ברקע
        self._stale    = ""         # מה שנשאר בשדה המספר, וההקשה הבאה באה במקומו
        self._held     = None       # הנתונים של השיחה שבהמתנה
        self._answered = None       # המספר של שיחה ממתינה שענו לה עכשיו
        self._talk_job = None
        self._dialed   = "", 0.0    # המספר האחרון שחויג, ומתי
        self._todo     = []         # מה נשאר לקרוא מהטלפון, לפי הסדר
        self._sent     = False      # הראשון בתור כבר נשלח ומחכים לתשובה
        self._sync_job = None
        self._shown    = None
        self._told_tray = False
        self._old_told = False      # כבר נאמר שה-Windows ישן מדי
        self._new      = None       # הגרסה החדשה שמחכה: {"version", "notes", "url", ...}
        self._new_told = ""         # על איזו גרסה כבר קפצה הודעה
        self._new_file = ""         # הקובץ שהורד ומחכה לסוף השיחה
        self._getting  = False      # מוריד עכשיו
        self._checking = False
        self._check_note = None     # מה לעשות עם התוצאה של בדיקה ידנית
        self._check_failed = False
        self._dial_buf = StringVar(value="")
        self._dial_buf.trace_add("write", lambda *_: self._call and self._popup.shown and self._show_popup())
        self._muted    = False

        self._ring_flash = False
        self._ring_muted = False
        self._ring_job   = None
        self._setup_win  = None
        self._setup_done = False
        self._installed  = False
        self._quiet_sync = True
        self._target     = None
        self._attempt    = 0
        self._try_text   = ""
        self._fail_win   = None

        self._style_lists()
        self._build_ui()
        self._recorder = recorder.Recorder(lambda e: self._eq.put(("record", e)))
        self._rec_since = None      # מתי התחילה ההקלטה
        self._popup = CallPopup(lambda tag: self._eq.put(("popup", tag)))
        self._popup.key = self._answer_key()
        self._key_at = 0.0          # מתי ענו בפעם האחרונה במקש
        self._tray = tray.Tray(ICON_PATH, APP_TITLE, lambda e: self._eq.put(("tray", e)), self._tray_menu)
        self.protocol("WM_DELETE_WINDOW", self._to_tray)
        self.bind("<Button-1>", self._click_outside, add="+")
        for key in ("<Return>", "<KP_Enter>"):
            self.bind(key, self._enter)
        self.bind("<Key>", self._typed, add="+")
        self._dial_entry.bind("<Key>", self._typed, add="+")
        self._dial_entry.bind("<<Paste>>", self._paste_number)
        self._dial_entry.bind("<<Copy>>", self._copy_number)
        self.bind("<Control-KeyPress>", self._shortcut)
        for w in (self._dial_entry, self._lbl_caller, self._lbl_call_state):
            w.bind("<Button-3>", self._number_menu)
        self._poll_events()
        self.after(SAVE_AGAIN, self._save_later)
        self._refresh_contacts()
        self._refresh_calls()
        self._add_debug(f"📄 קובץ לוג: {LOG_PATH}")
        self._scan()
        self.after(1500, self._check_updates)
        self.after(1000, self._tell_old_windows)
        self.after(20000, updater.clean) if updater.enabled() else None
        if "--updated" in sys.argv:
            self._tell_update(f"✔ התוכנה עודכנה לגרסה {updater.short(setup_bridge.VERSION)}.")
        elif "--update-failed" in sys.argv:
            self._tell_update("⚠ העדכון לא הצליח, והגרסה הקודמת ממשיכה לעבוד. אפשר לנסות שוב.")

    # ══════════════════════════════════════ בניית ממשק ═══════════════

    def _build_ui(self):
        top = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=0,
                           border_width=1, border_color=C_BORDER)
        top.pack(fill="x")

        ctk.CTkLabel(top, text="📞  " + APP_TITLE,
                     font=(FONT_HE, 13, "bold"),
                     text_color=C_ACCENT).pack(side="right", padx=(8, 16), pady=10)
        self._credit = ctk.CTkLabel(top, text=install.CREDIT, font=(FONT_HE, 12, "bold"), text_color=C_TEXT, cursor="hand2")
        self._credit.pack(side="right", padx=(0, 12))
        self._credit.bind("<Button-1>", lambda e: webbrowser.open(updater.HOME))

        self._lbl_status = ctk.CTkLabel(
            top, text="● מנותק", font=FONT_STATUS, text_color=C_RED)
        self._lbl_status.pack(side="right", padx=12)

        Button(top, text="⚙ הגדרות", command=self._open_options, width=90, height=28, font=FONT_LABEL,
                      fg_color=C_BTN, hover_color=C_BTN_HOV).pack(side="left", padx=(12, 0))
        # מופיע רק כשיש גרסה חדשה
        self._btn_update = Button(top, text="", command=self._update_now, height=28, font=(FONT_HE, 12, "bold"),
                                         fg_color=C_NEW, hover_color=C_YES_HOV)
        self._lbl_audio_status = ctk.CTkLabel(
            top, text="", font=FONT_STATUS, text_color=C_SUBTEXT)
        self._lbl_audio_status.pack(side="left", padx=12)

        body = ctk.CTkFrame(self, fg_color=C_BG)
        body.pack(fill="both", expand=True, padx=10, pady=8)
        body.columnconfigure(0, weight=2)
        body.columnconfigure(1, weight=3)
        body.columnconfigure(2, weight=2)
        body.rowconfigure(0, weight=1)

        self._build_panel_right(body)
        self._build_panel_center(body)
        self._build_panel_left(body)

        self._notice_job = None
        self._notice = ctk.CTkLabel(self, text="", font=FONT_LABEL, text_color=C_SUBTEXT, height=22)
        self._notice.pack(side="bottom", anchor="e", padx=20, pady=(0, 4), before=body)

        # לוח טכני, מוסתר. מפעילים אותו בהגדרות כשצריך לבדוק תקלה
        self._body = body
        bot = self._tech = ctk.CTkFrame(self, fg_color=C_PANEL, corner_radius=0,
                           border_width=1, border_color=C_BORDER, height=140)
        bot.pack_propagate(False)
        self._show_tech()

        ctk.CTkLabel(bot, text="מה קורה בחיבור:", font=(FONT_HE, 10, "bold"),
                     text_color=C_SUBTEXT).pack(anchor="e", padx=8, pady=(4, 0))

        self._debug_box = ctk.CTkTextbox(
            bot, font=(FONT_HE, 11), fg_color=C_CARD,
            text_color=C_TEXT, border_width=1, border_color=C_BORDER)
        self._debug_box.pack(fill="both", expand=True, padx=8, pady=(2, 6))
        self._debug_box.tag_config("rtl", justify="right")

    def _show_tech(self):
        if self._settings["show_tech"]:
            self._tech.pack(fill="x", side="bottom", before=self._body)
        else:
            self._tech.pack_forget()

    # ── פאנל ימין: מכשירים + אנשי קשר ──────────────────────────────
    def _build_panel_right(self, parent):
        f = ctk.CTkFrame(parent, fg_color=C_PANEL, corner_radius=10,
                         border_width=1, border_color=C_BORDER)
        f.grid(row=0, column=2, sticky="nsew", padx=(6, 0))
        f.columnconfigure(0, weight=1)
        f.columnconfigure(1, weight=1)
        f.rowconfigure(6, weight=2)

        ctk.CTkLabel(f, text="מכשירי Bluetooth", font=FONT_TITLE,
                     text_color=C_ACCENT).grid(
            row=0, column=1, padx=12, pady=(12, 4), sticky="e")

        self._btn_scan = Button(
            f, text="⟳ סרוק", command=self._scan,
            fg_color=C_ACCENT, hover_color=C_BLUE_HOV,
            font=FONT_LABEL, height=28, width=90, corner_radius=6)
        self._btn_scan.grid(row=0, column=0, padx=12, pady=(12, 4), sticky="w")

        ctk.CTkLabel(f, text="לחץ על הטלפון שלך כדי להתחבר", font=FONT_LABEL, text_color=C_SUBTEXT).grid(
            row=1, column=0, columnspan=2, padx=12, sticky="e")
        self._device_list = ctk.CTkScrollableFrame(
            f, height=84, fg_color=C_CARD, border_width=1, border_color=C_BORDER, corner_radius=6)
        self._device_list.grid(row=2, column=0, columnspan=2, padx=12, pady=4, sticky="ew")
        self._device_list._scrollbar.configure(height=0)        # אחרת פס הגלילה כופה גובה של 200
        self._fill_devices("מחפש טלפונים מצומדים…")

        self._btn_disconnect = Button(
            f, text="✕ נתק", command=self._disconnect,
            fg_color=("#fbe3e3", "#3b1f1f"), hover_color=("#f6cccc", "#5a2020"),
            text_color=("#a11616", "#DCE4EE"),
            font=FONT_LABEL, height=28, corner_radius=6)
        self._btn_disconnect.grid(row=3, column=0, columnspan=2,
                                  padx=12, pady=(0, 8), sticky="ew")

        ctk.CTkLabel(f, text="אנשי קשר", font=FONT_TITLE,
                     text_color=C_ACCENT).grid(
            row=4, column=0, columnspan=2, padx=12, pady=(8, 4), sticky="e")

        row_s = ctk.CTkFrame(f, fg_color="transparent")
        row_s.grid(row=5, column=0, columnspan=2, padx=12, sticky="ew")
        row_s.columnconfigure(1, weight=1)

        ctk.CTkLabel(row_s, text="חיפוש", font=FONT_LABEL, text_color=C_SUBTEXT).grid(row=0, column=2, padx=(6, 0))
        self._search_var = StringVar()
        self._search_var.trace_add("write", self._filter_contacts)
        self._search_entry = ctk.CTkEntry(
            row_s, textvariable=self._search_var,
            fg_color=C_CARD, border_color=C_BORDER,
            font=FONT_LABEL, height=30, justify="right")
        self._search_entry.grid(row=0, column=1, sticky="ew", pady=4)

        box, self._tree = self._make_list(f, (("number", 105), ("name", 150)))
        box.grid(row=6, column=0, columnspan=2, padx=12, pady=(0, 6), sticky="nsew")
        self._tree.bind("<<TreeviewSelect>>", self._pick_contact)
        self._tree.bind("<Double-1>", self._dial_contact)
        self._tree.bind("<Delete>", lambda e: self._delete_contact())

        kw = dict(fg_color=C_BTN, hover_color=C_BTN_HOV, font=FONT_LABEL, height=30, corner_radius=6)
        bar = ctk.CTkFrame(f, fg_color="transparent")
        bar.grid(row=7, column=0, columnspan=2, padx=10, sticky="ew")
        for i, (text, cmd) in enumerate((("מחק", self._delete_contact), ("ערוך", self._edit_contact),
                                         ("＋ הוסף", self._add_contact))):
            bar.columnconfigure(i, weight=1, uniform="b")
            Button(bar, text=text, command=cmd, width=60, **kw).grid(row=0, column=i, padx=2, sticky="ew")
        self._btn_import = Button(f, text="⟳ עדכן מהטלפון", command=self._import_phone,
                                         width=100, **{**kw, "fg_color": C_ACCENT})
        self._btn_import.grid(row=8, column=1, padx=(3, 12), pady=(6, 12), sticky="ew")
        Button(f, text="ייבא מקובץ", command=self._import_file, width=100, **kw
                      ).grid(row=8, column=0, padx=(12, 3), pady=(6, 12), sticky="ew")

    # ── פאנל מרכז: לוח חיוג + מסך שיחה ────────────────────────────
    def _build_panel_center(self, parent):
        f = ctk.CTkFrame(parent, fg_color=C_PANEL, corner_radius=10,
                         border_width=1, border_color=C_BORDER)
        f.grid(row=0, column=1, sticky="nsew", padx=4)
        f.columnconfigure(0, weight=1)

        self._lbl_caller = ctk.CTkLabel(
            f, text="—", font=FONT_BIG, text_color=C_TEXT)
        self._lbl_caller.grid(row=0, column=0, pady=(22, 4))

        self._lbl_call_state = ctk.CTkLabel(
            f, text="ממתין לחיבור…",
            font=(FONT_HE, 11), text_color=C_SUBTEXT)
        self._lbl_call_state.grid(row=1, column=0, pady=(0, 10))

        line = ctk.CTkFrame(f, fg_color="transparent")
        line.grid(row=2, column=0, padx=28, pady=(0, 8), sticky="ew")
        line.columnconfigure(1, weight=1)
        for col, text, cmd in ((0, "העתק", self._copy_number), (2, "הדבק", self._paste_number)):
            Button(line, text=text, command=cmd, width=58, height=48, font=(FONT_HE, 12), fg_color=C_BTN, hover_color=C_BTN_HOV,
                   corner_radius=8).grid(row=0, column=col)
        dial_entry = self._dial_entry = ctk.CTkEntry(
            line, textvariable=self._dial_buf,
            font=FONT_DIAL, height=48,
            fg_color=C_CARD, border_color=C_BORDER,
            justify="center")
        dial_entry.grid(row=0, column=1, padx=6, sticky="ew")

        pad = ctk.CTkFrame(f, fg_color="transparent")
        pad.grid(row=3, column=0, padx=28, pady=4)
        for r, row in enumerate([("1","2","3"),("4","5","6"),("7","8","9"),("*","0","#")]):
            for c, ch in enumerate(row):
                Button(
                    pad, text=ch, width=78, height=44,
                    font=("Consolas", 18, "bold"),
                    fg_color=C_BTN, hover_color=C_BTN_HOV,
                    corner_radius=8,
                    command=lambda x=ch: self._key_press(x)
                ).grid(row=r, column=c, padx=3, pady=3)

        for col, span, text, cmd in ((0, 1, "נקה", lambda: self._dial_buf.set("")), (1, 2, "⌫ מחק", self._key_back)):
            Button(
                pad, text=text, width=78, height=40,
                font=(FONT_HE, 13),
                fg_color=C_BTN, hover_color=C_BTN_HOV,
                corner_radius=8, command=cmd
            ).grid(row=4, column=col, columnspan=span, padx=3, pady=3, sticky="ew")

        ctrl = ctk.CTkFrame(f, fg_color="transparent")
        ctrl.grid(row=4, column=0, padx=28, pady=(10, 6), sticky="ew")
        for i in range(3):
            ctrl.columnconfigure(i, weight=1)

        self._btn_answer = Button(
            ctrl, text="✔ ענה",
            fg_color=C_YES, hover_color=C_YES_HOV,
            font=(FONT_HE, 13, "bold"), height=48, corner_radius=8,
            command=self._answer)
        self._btn_answer.grid(row=0, column=2, padx=3, sticky="ew")

        self._btn_dial_call = Button(
            ctrl, text="📞 חייג",
            fg_color=C_CALL, hover_color=C_CALL_HOV,
            font=(FONT_HE, 13, "bold"), height=48, corner_radius=8,
            command=self._dial)
        self._btn_dial_call.grid(row=0, column=1, padx=3, sticky="ew")

        self._btn_hangup = Button(
            ctrl, text="✕ נתק שיחה",
            fg_color=C_END, hover_color=C_END_HOV,
            font=(FONT_HE, 13, "bold"), height=48, corner_radius=8,
            command=self._hangup)
        self._btn_hangup.grid(row=0, column=0, padx=3, sticky="ew")

        aud = ctk.CTkFrame(f, fg_color="transparent")
        aud.grid(row=5, column=0, padx=28, pady=(4, 12), sticky="ew")
        for i in range(3):
            aud.columnconfigure(i, weight=1)
        self._btn_mute = Button(
            aud, text="השתק מיקרופון", command=self._toggle_mute,
            fg_color=C_BTN, hover_color=C_BTN_HOV,
            font=(FONT_HE, 11), height=32, corner_radius=6)
        self._btn_mute.grid(row=0, column=0, padx=3, sticky="ew")
        Button(
            aud, text="העבר קול לטלפון", command=lambda: self._phone.audio_to_pc(False),
            fg_color=C_BTN, hover_color=C_BTN_HOV,
            font=(FONT_HE, 11), height=32, corner_radius=6
        ).grid(row=0, column=1, padx=3, sticky="ew")
        Button(
            aud, text="העבר קול למחשב", command=lambda: self._phone.audio_to_pc(True),
            fg_color=C_BTN, hover_color=C_BTN_HOV,
            font=(FONT_HE, 11), height=32, corner_radius=6
        ).grid(row=0, column=2, padx=3, sticky="ew")
        self._btn_record = Button(
            aud, text="⏺ הקלט שיחה", command=self._toggle_record,
            fg_color=C_BTN, hover_color=C_BTN_HOV,
            font=(FONT_HE, 11), height=32, corner_radius=6)
        self._btn_record.grid(row=1, column=0, columnspan=3, padx=3, pady=(6, 0), sticky="ew")

        # כשיש שיחה בהמתנה: מי ממתין, וחזרה אליה
        two = self._two = ctk.CTkFrame(f, fg_color="transparent")
        two.grid(row=6, column=0, padx=28, pady=(0, 12), sticky="ew")
        two.columnconfigure(0, weight=1)
        kw = dict(font=(FONT_HE, 13, "bold"), height=44, corner_radius=8)
        self._btn_held = Button(two, text="", command=self._answer, fg_color=C_HELD, hover_color=C_HELD_HOV, **kw)
        self._btn_held.grid(row=0, column=0, padx=3, sticky="ew")
        two.grid_remove()

    # ── פאנל שמאל: שיחות אחרונות ───────────────────────────────────
    def _build_panel_left(self, parent):
        calls = ctk.CTkFrame(parent, fg_color=C_PANEL, corner_radius=10, border_width=1, border_color=C_BORDER)
        calls.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        ctk.CTkLabel(calls, text="שיחות אחרונות", font=FONT_TITLE, text_color=C_ACCENT).pack(pady=(12, 4))
        kw = dict(fg_color=C_BTN, hover_color=C_BTN_HOV, font=FONT_LABEL, height=30, corner_radius=6)

        self._calls_view = CallsView(calls, self._pick_call,
                                     lambda: self._dial(), lambda: self._phone.call_status)
        self._calls_view.pack(fill="both", expand=True, padx=4, pady=4)
        Button(calls, text="⟳ עדכן מהטלפון", command=lambda: self._fetch("calls"), **kw
                      ).pack(fill="x", padx=4, pady=3)
        Button(calls, text="הגדרות קול", command=self._open_sound, **kw).pack(fill="x", padx=4, pady=3)


    @staticmethod
    def _style_lists():
        st = ttk.Style()
        st.theme_use("clam")
        st.configure("K.Treeview", background=shade(C_CARD), fieldbackground=shade(C_CARD), foreground=shade(C_TEXT),
                     borderwidth=0, rowheight=28, font=(FONT_HE, 11))
        st.map("K.Treeview", background=[("selected", shade(C_ACCENT))], foreground=[("selected", "white")])
        st.layout("K.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    @staticmethod
    def _make_list(parent, cols):
        """רשימה מהירה גם עם אלפי שורות. העמודה הימנית היא האחרונה."""
        box = ctk.CTkFrame(parent, fg_color=C_CARD, corner_radius=6)
        box.rowconfigure(0, weight=1)
        box.columnconfigure(1, weight=1)
        t = ttk.Treeview(box, columns=[c for c, _ in cols], show="", style="K.Treeview", selectmode="browse")
        for c, width in cols:
            t.column(c, width=width, minwidth=40, anchor="e", stretch=c == "name")
        sb = ctk.CTkScrollbar(box, command=t.yview, button_color=C_BORDER)
        t.configure(yscrollcommand=sb.set)
        t.grid(row=0, column=1, sticky="nsew", padx=4, pady=4)
        sb.grid(row=0, column=0, sticky="ns")
        return box, t

    # ══════════════════════════════════════ פעולות ════════════════════

    # ── הכנה חד-פעמית ───────────────────────────────────────────────
    def _first_setup(self):
        if setup_bridge.developer_mode():
            self._install_bridge()
            return
        w = self._setup_win = ctk.CTkToplevel(self)
        w.iconbitmap(ICON_PATH)
        w.title("הכנה חד-פעמית")
        w.geometry("460x250")
        w.configure(fg_color=C_PANEL)
        w.attributes("-topmost", True)
        ctk.CTkLabel(w, text="נשאר אישור אחד, בפעם הראשונה בלבד",
                     font=(FONT_HE, 16, "bold"), text_color=C_TEXT).pack(pady=(20, 8))
        self._setup_text = ctk.CTkLabel(
            w, font=(FONT_HE, 13), text_color=C_TEXT, justify="right", wraplength=410,
            text="כדי שישמעו את השיחה במחשב, Windows דורש להפעיל \"מצב מפתח\".\n"
                 "לחץ על הכפתור, ובחלון שייפתח הפעל את המתג \"מצב מפתח\".\n"
                 "את כל השאר התוכנה תעשה לבד.\n\n"
                 "שים לב: המתג מאפשר ל-Windows להתקין גם תוכנות לא חתומות.")
        self._setup_text.pack(padx=20)
        Button(w, text="פתח את ההגדרה", font=(FONT_HE, 13, "bold"), height=40,
                      fg_color=C_ACCENT, command=setup_bridge.open_developer_settings
                      ).pack(pady=16)
        self._wait_for_switch()

    def _wait_for_switch(self):
        if not self._setup_win or not self._setup_win.winfo_exists():
            self._add_debug("⚠ ההכנה לא הושלמה, ולכן לא יהיה קול במחשב. "
                            "כדי להשלים, סגור את התוכנה ופתח אותה שוב.")
        elif setup_bridge.developer_mode():
            self._setup_win.destroy()
            self._install_bridge()
        else:
            self.after(1000, self._wait_for_switch)

    def _install_bridge(self):
        self._add_debug("מתקין את רכיב הדיבורית, זה לוקח כמה שניות…")
        self._btn_scan.configure(state="disabled", text="מתקין…")
        self._busy = "setup"

        def work():
            self._phone.win.close()     # Windows מסרב לעדכן רכיב שעדיין פועל
            self._eq.put(("registered", setup_bridge.register()))
        threading.Thread(target=work, daemon=True).start()

    def _setup_finished(self, err):
        self._installed = True
        self._busy = ""
        self._btn_scan.configure(state="normal", text="⟳ סרוק")
        if err:
            log.error("the helper was not registered: %s", err)
            self._add_debug("✗ רכיב הקול לא נרשם ב-Windows")
            self._alert(messagebox.showerror, "רכיב הקול לא נרשם", "דיבורית נפתחה, אבל Windows לא רשם את הרכיב שמעביר את הקול למחשב.\n\n"
                        + setup_bridge.explain(err))
            return
        self._add_debug("✔ ההכנה הושלמה")
        self._scan()

    def _alert(self, box, title, text):
        """הודעה מתוך אירוע. נפתחת אחרי שהאירוע הסתיים, אחרת שיחות נכנסות לא יצלצלו עד שילחצו אישור."""
        self.after(1, lambda: box(title, text))

    def _scan(self):
        self._quiet_scan = False
        self._btn_scan.configure(state="disabled", text="סורק…")
        self._devices = []
        self._fill_devices("מחפש מכשירים…")
        threading.Thread(target=self._phone.scan, daemon=True).start()

    # ── רשימת הטלפונים: לחיצה על טלפון מחברת אותו ──
    def _fill_devices(self, empty=""):
        for c in self._device_list.winfo_children():
            c.destroy()
        self._dev_rows = []
        if not self._devices:
            ctk.CTkLabel(self._device_list, text=empty, font=(FONT_HE, 12), text_color=C_SUBTEXT, justify="right",
                         wraplength=230).pack(anchor="e", padx=4, pady=4)
        for target in self._devices:
            row = ctk.CTkFrame(self._device_list, fg_color=C_BTN, corner_radius=6, cursor="hand2")
            row.pack(fill="x", pady=2)
            ctk.CTkLabel(row, text=f"\u202b{target[1]}\u202c", font=(FONT_HE, 13), text_color=C_TEXT
                         ).pack(side="right", padx=10, pady=3)
            state = ctk.CTkLabel(row, text="", font=FONT_LABEL)
            state.pack(side="left", padx=10)
            for w in (row, *row.winfo_children()):
                w.bind("<Button-1>", lambda e, t=target: self._pick_device(t))
                w.bind("<Enter>", lambda e, r=row: r.configure(fg_color=C_BTN_HOV))
                w.bind("<Leave>", lambda e, r=row: r.configure(fg_color=C_BTN))
            self._dev_rows.append((target, row, state))
        self._mark_devices()

    def _mark_devices(self):
        """מסמן ברשימה מי מחובר ומי בדרך."""
        for target, row, state in self._dev_rows:
            mac = mac_from_id(target[0])
            if self._next == target or (self._busy in ("connect", "dial") and self._target == target):
                text, color = "מתחבר…", C_AMBER
            elif mac and mac == self._phone.mac:
                text, color = "\u202b● מחובר\u202c", C_GREEN
            else:
                text, color = "", C_SUBTEXT
            state.configure(text=text, text_color=color)
            row.configure(border_width=1 if text else 0, border_color=color)

    def _pick_device(self, target):
        if self._busy in ("setup", "dial"):
            self._add_debug("רגע, הפעולה הקודמת עוד לא הסתיימה.")
        elif self._phone.connected:
            if self._phone.mac == mac_from_id(target[0]) and self._phone.mode == "windows":
                return
            if self._phone.call_status:
                self._add_debug("אפשר לעבור לטלפון אחר אחרי שהשיחה תסתיים.")
                return
            waiting, self._next = self._next, target
            self._stop_reading()
            self._show_phone()              # מה שכבר שמור מהטלפון החדש מופיע מיד
            if not waiting:                 # קודם משחררים את הנוכחי, והחיבור החדש מתחיל כשהוא התנתק
                self._add_debug("משחרר את הטלפון הנוכחי…")
                threading.Thread(target=self._phone.disconnect if self._phone.mode == "at" else self._phone.release,
                                 daemon=True).start()
            self._mark_devices()
        elif self._busy != "connect" or self._target != target:
            if self._busy:
                self._phone.abort()         # באמצע חיבור לטלפון אחר
            self._connect(target)

    # ── חיבור לבד כשטלפון מוכר מתקרב ──
    def _auto_later(self, ms=None):
        if self._auto_job:
            self.after_cancel(self._auto_job)
        self._auto_job = self.after(AUTO_WAIT if ms is None else ms, self._auto_next)

    def _auto_next(self):
        self._auto_job = None
        if not self._auto or self._phone.connected or self._busy:
            return
        order = self._settings["phones"]
        found = sorted((d for d in self._devices if mac_from_id(d[0]) in order),
                       key=lambda d: order.index(mac_from_id(d[0])))
        if not found:
            if order:
                self._lbl_status.configure(text="● ממתין לבלוטוס…", text_color=C_AMBER)
                self._rescan_later()
            return
        target = found[self._auto_i % len(found)]
        self._auto_i += 1
        self._auto_now = True
        self._target = target
        self._attempt += 1
        self._lbl_status.configure(text="● ממתין שהטלפון יתקרב…", text_color=C_AMBER)
        threading.Thread(target=self._phone.connect, args=(target, True), daemon=True).start()
        self.after(AUTO_LIMIT, self._auto_stuck, self._attempt)

    def _auto_stuck(self, attempt):
        if self._auto_now and attempt == self._attempt:
            log.warning("quiet connect: no answer")
            self._phone.abort()
            self._auto_failed("")

    def _auto_failed(self, text):
        """ממשיכים לנסות כל עוד הטלפון לא כאן, ומדי פעם מתחילים מחדש כמו בפתיחת התוכנה:
        אחרי שהבלוטוס כבה ונדלק, מה ש-Windows נתן קודם לא תמיד תקף."""
        self._auto_now = False
        self._auto_fails += 1
        if text == REASONS["NoDevice"] or self._auto_fails % FRESH_EVERY == 0:
            self._rescan_later(AUTO_WAIT, True)
        else:
            self._auto_later()

    def _rescan_later(self, ms=None, fresh=False):
        if self._auto_job:
            self.after_cancel(self._auto_job)
        self._auto_job = self.after(RESCAN_WAIT if ms is None else ms, self._rescan, fresh)

    def _rescan(self, fresh=False):
        self._auto_job = None
        if self._auto and not self._phone.connected and not self._busy:
            self._quiet_scan = True
            self._scans += 1
            threading.Thread(target=self._phone.scan, args=(True, fresh), daemon=True).start()
            self.after(SCAN_LIMIT, self._scan_stuck, self._scans)

    def _scan_stuck(self, number):
        """בלי זה, חיפוש אחד שלא נענה היה עוצר את ההתחברות מחדש לתמיד."""
        if number == self._scans and self._quiet_scan and self._phone.scanning and not self._busy:
            log.warning("quiet scan: no answer")
            self._phone.abort()
            self._rescan_later(AUTO_WAIT, True)

    def _lost_too_long(self):
        self._lost_job = None
        if self._auto and self._phone.connected:        # חיבור חדש מההתחלה, לטלפון הזה או לאחר שכבר כאן
            threading.Thread(target=self._phone.release, daemon=True).start()

    def _on_connected(self):
        mac = self._phone.mac
        self._auto, self._auto_now, self._auto_i, self._auto_fails = True, False, 0, 0
        if mac:
            order = self._settings["phones"]
            if mac in order:
                order.remove(mac)
            order.insert(0, mac)
            self._save_settings()
        self._show_phone(True)
        if self._phone.mode == "windows":
            self._stop_reading()
            self._sync_job = self.after(2500, self._sync, mac)

    def _sync(self, mac):
        """מושך אנשי קשר ושיחות. בשקט: טלפון שלא מאפשר לא מקפיץ הודעה."""
        if mac and mac == self._phone.mac:
            self._quiet_sync = True
            self._read_phone(["phonebook", "calls"])

    def _read_phone(self, todo):
        self._todo, self._sent = todo, False
        self._read_next(self._phone.mac)

    def _read_later(self, ms):
        if self._sync_job:
            self.after_cancel(self._sync_job)
        self._sync_job = self.after(ms, self._read_next, self._phone.mac)

    def _read_next(self, mac):
        self._sync_job = None
        if self._call and self._todo:
            self._read_later(3000)          # לא מעמיסים על הבלוטוס באמצע שיחה
        elif self._todo and mac and mac == self._phone.mac:
            self._sent = True
            self._phone.transfer(self._todo[0], mac)

    def _read_done(self, cmd):
        if self._sent and self._todo and self._todo[0] == cmd:
            self._todo.pop(0)
            self._sent = False
            self._read_later(150)

    def _stop_reading(self):
        self._todo, self._sent = [], False
        if self._sync_job:
            self.after_cancel(self._sync_job)
            self._sync_job = None

    def _show_phone(self, force=False):
        """מחליף את אנשי הקשר והשיחות שעל המסך לאלה של הטלפון הנוכחי."""
        mac = self._shown_mac()
        if force or mac != self._shown:
            self._shown = mac
            self._refresh_contacts()
            self._refresh_calls()

    def _connect(self, target):
        self._close_fail()
        if self._auto_now:
            self._auto_now = False
            self._phone.abort()         # המשתמש בחר בעצמו; לא לחכות לניסיון שברקע
        self._target = target
        self._attempt += 1
        self._try_text = ""
        self._busy = "connect"
        self._mark_devices()
        self._show_phone()
        self._add_debug(f"מתחבר אל {target[1]}…")
        self._tick(self._attempt, 0)
        threading.Thread(target=self._phone.connect, args=(target,), daemon=True).start()

    def _tick(self, attempt, sec):
        """מונה שניות, כדי שיהיה ברור שהתוכנה עובדת, ועוצר ניסיון שנתקע."""
        if attempt != self._attempt:
            return
        if sec >= 300:
            self._phone.abort()
            self._show_failure(REASONS["Timeout"])
            return
        self._lbl_status.configure(text=f"● מתחבר… {sec} שניות  {self._try_text}", text_color=C_AMBER)
        self.after(1000, self._tick, attempt, sec + 1)

    def _end_attempt(self):
        self._attempt += 1
        self._busy = ""
        self._mark_devices()

    def _close_fail(self):
        if self._fail_win and self._fail_win.winfo_exists():
            self._fail_win.destroy()
        self._fail_win = None

    def _show_failure(self, text):
        # חלון רגיל ולא הודעה חוסמת, כדי שהתוכנה תמשיך להגיב
        self._end_attempt()
        self._close_fail()
        self._lbl_status.configure(text="● לא מחובר", text_color=C_RED)
        if self._auto:
            self._auto_later(20000)
        self._add_debug(f"✗ {text}")
        w = self._fail_win = ctk.CTkToplevel(self)
        w.iconbitmap(ICON_PATH)
        w.title("החיבור לא הצליח")
        w.geometry("470x270")
        w.configure(fg_color=C_PANEL)
        w.attributes("-topmost", True)
        ctk.CTkLabel(w, text=text, font=(FONT_HE, 13), text_color=C_TEXT,
                     justify="right", wraplength=420).pack(padx=20, pady=(20, 12))
        for label, cmd, color in (
                ("פתח הרשאות", setup_bridge.open_phone_privacy, C_ACCENT),
                ("נסה שוב", lambda: self._connect(self._target), C_YES),
                ("התחבר לחיוג בלבד (הקול בטלפון)", self._dial_only, C_BTN)):
            Button(w, text=label, command=cmd, fg_color=color, height=36,
                          font=(FONT_HE, 12, "bold")).pack(padx=40, pady=4, fill="x")

    def _dial_only(self):
        self._close_fail()
        self._busy = "dial"
        self._mark_devices()
        self._add_debug("מנסה להתחבר לחיוג בלבד, עד 45 שניות…")
        threading.Thread(target=self._phone.connect_dial_only, daemon=True).start()

    def _disconnect(self):
        self._next = None
        self._auto = self._auto_now = False      # עד שיתחבר שוב בעצמו או שהתוכנה תיפתח מחדש
        if not self._phone.connected:
            self._end_attempt()
            self._lbl_status.configure(text="● מנותק", text_color=C_RED)
        threading.Thread(target=self._phone.disconnect, daemon=True).start()

    def _answer(self):
        """עונה. כשיש שיחה נוספת: עונה לממתינה, או חוזר לזו שבהמתנה."""
        if self._other and self._other["state"] == "joined":
            return
        second = self._other or self._call and self._call["status"] == "Held"
        threading.Thread(target=self._phone.second if second else self._phone.answer, daemon=True).start()

    def _answer_key(self):
        key = self._settings["answer_key"]
        return tuple(key) if hotkey.valid(key) else None

    def _answer_by_key(self):
        """מקש המענה עונה רק כשבאמת מצלצל, ולחיצה כפולה עונה פעם אחת."""
        rings = self._call and (self._call["status"] == "Incoming" or self._other and self._other["state"] == "on")
        if rings and time.monotonic() - self._key_at > 2:
            self._key_at = time.monotonic()
            self._answer()

    def _popup_hangup(self):
        if self._other and self._other["state"] == "on":        # החלונית מציגה את הממתינה, ולכן "דחה" הוא עליה
            self._other["refused"] = True
            threading.Thread(target=self._phone.reject_second, daemon=True).start()
        else:
            self._hangup()

    def _hangup(self):
        if self._call and self._call["status"] == "Incoming":
            self._call["refused"] = True
        elif self._call and not self._settings["keep_keys"]:       # מיד, ולא רק כש-Windows ידווח על הסיום
            self._dial_buf.set("")
        threading.Thread(target=self._phone.hangup, daemon=True).start()

    def _can_add(self):
        """האם אפשר עכשיו לחייג לשיחה נוספת."""
        return bool(self._call) and not self._other and self._call["status"] in ("Talking", "Held") and self._phone.mode == "windows"

    def _dial(self):
        num = self._dial_buf.get().strip()
        more = bool(self._call) and self._phone.mode == "windows"
        if more and not (num and self._can_add()):
            self._add_debug("⚠ " + ("הקש או בחר מספר, ואז לחץ שוב." if self._can_add() else
                                    {"Dialing": "אפשר לחייג לשיחה נוספת אחרי שיענו לשיחה הזאת.",
                                     "Incoming": "קודם ענה לשיחה הנכנסת או דחה אותה."}.get(self._call["status"]) if not self._other else
                                    "כבר יש שתי שיחות. נתק אחת מהן כדי לחייג לעוד מספר."))
            return
        if not num:
            last = next((c["number"] for c in self._book.calls(self._shown_mac()) if c["kind"] == "DIALED" and c["number"]), "")
            if last:
                self._dial_buf.set(last)
                self._add_debug("אפשר ללחוץ שוב על \"חייג\" כדי להתקשר למספר האחרון שחייגת.")
            else:
                messagebox.showwarning("אין מספר", "הזן מספר לחיוג.")
            return
        last, at = self._dialed
        if num == last and time.monotonic() - at < 1:       # לחיצה כפולה מחייגת פעם אחת
            return
        self._dialed = num, time.monotonic()
        if more:
            self._phone.clear_keys()
            self._add_debug("רגע, מעביר את השיחה להמתנה ומחייג…")
        threading.Thread(target=self._phone.dial, args=(num, more), daemon=True).start()

    def _enter(self, event):
        """אנטר מחייג מכל מקום בחלון, חוץ מתיבת החיפוש ומאמצע שיחה."""
        if str(event.widget).startswith(str(self._search_entry)) or self._phone.call_status:
            return
        if self._dial_buf.get().strip():
            self._dial()

    def _typed(self, event):
        """באמצע שיחה, ספרות מהמקלדת של המחשב נשלחות כהקשה, למשל לבחירת שלוחה."""
        if event.char and event.char in "0123456789*#" and self._phone.call_status in ("Talking", "Dialing") \
                and not str(event.widget).startswith(str(self._search_entry)):
            self._key_press(event.char)
            return "break"
        if event.char and event.char in "0123456789*#" and self._stale and self._stale == self._dial_buf.get():
            self._dial_buf.set("")          # התו עצמו נכנס לשדה מיד אחר כך

    def _add_key(self, ch):
        """מוסיף לשדה המספר. מה שנשאר בו מקודם מתחלף."""
        text, stale = self._dial_buf.get(), self._stale
        self._stale = ""
        self._dial_buf.set(ch if stale and text == stale else text + ch)

    def _key_press(self, ch):
        if self._call and self._phone.call_status in ("Talking", "Dialing"):       # גם לפני שענו: יישלח כשיענו
            self._phone.dtmf(ch)
            if self._call["status"] == "Dialing":       # השדה עוד מציג את המספר שמחייגים אליו
                self._call["typed"] += ch
                self._show_state(self._call)
                self._show_popup()
            else:
                self._add_key(ch)
        else:
            self._add_key(ch)

    # ── העתקה והדבקה ──
    def _shortcut(self, event):
        """Ctrl+C / Ctrl+V מכל מקום בחלון, גם כשהמקלדת בעברית: אז tkinter לא מזהה אותם בעצמו."""
        what = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "<<SelectAll>>"}.get(event.keycode)
        if not what or event.state & 0x20000:            # Alt: זה תו רגיל ולא קיצור
            return
        w = event.widget
        if isinstance(w, (Entry, Text)):
            if event.keysym.lower() not in ("v", "c", "x", "a"):
                w.event_generate(what)
        elif what == "<<Paste>>" and w.winfo_toplevel() is self:
            self._paste_number()
        elif what == "<<Copy>>" and w.winfo_toplevel() is self:
            self._copy_number()

    def _paste_number(self, _=None):
        """מספר שלם מחליף את מה שבשדה. כמה ספרות נכנסות במקום הסמן."""
        try:
            num = find_number(self.clipboard_get())
        except TclError:            # ריק, או תמונה
            num = ""
        box = self._dial_entry
        if not num:
            self._add_debug("אין מספר טלפון במה שהעתקת.")
        elif sum(c.isdigit() for c in num) < 7 and self._dial_buf.get() and self._dial_buf.get() != self._stale:
            at = box.index("sel.first" if box.select_present() else "insert")
            if box.select_present():
                box.delete("sel.first", "sel.last")
            box.insert(at, num)
        else:
            self._put_number(num)
            box.icursor("end")
        return "break"

    def _copy_number(self, _=None):
        """מה שסומן בשדה, או כל המספר. כשהשדה ריק: המספר של השיחה."""
        box = self._dial_entry
        num = box.selection_get() if box.select_present() else self._dial_buf.get().strip() or (self._call or {}).get("number") or ""
        if num:
            self.clipboard_clear()
            self.clipboard_append(num)
            self._add_debug("✔ המספר הועתק.")
        else:
            self._add_debug("אין מספר להעתיק.")
        return "break"

    def _number_menu(self, event):
        m = Menu(self, tearoff=0, font=(FONT_HE, 10))
        m.add_command(label="העתק", command=self._copy_number)
        m.add_command(label="הדבק", command=self._paste_number)
        m.add_command(label="נקה", command=lambda: self._dial_buf.set(""))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _key_back(self):
        self._dial_buf.set(self._dial_buf.get()[:-1])

    @staticmethod
    def _load_settings():
        d = {"phones": [], "ring_name": "צלצול 1", "announce": "off", "show_tech": False, "key_speed": "רגיל", "keep_keys": False, "theme": "dark", "answer_key": None}
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as fh:
                d.update(json.load(fh))
        except (OSError, ValueError, TypeError):
            pass
        return d

    def _save_settings(self):
        tmp = SETTINGS_PATH + ".tmp"            # כיבוי באמצע כתיבה לא מוחק את ההגדרות
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._settings, fh, ensure_ascii=False)
            os.replace(tmp, SETTINGS_PATH)
            self._unsaved = False
        except OSError as exc:
            if not self._unsaved:
                log.warning("settings were not saved: %s", exc)
            self._unsaved = True

    def _save_waiting(self):
        """מה שלא נשמר כי הכונן מנותק נשמר כשהוא חוזר."""
        if self._book.unsaved:
            self._book.save()
        if self._unsaved:
            self._save_settings()
        waits = self._book.unsaved or self._unsaved
        if waits != self._save_told:
            self._save_told = waits
            self._add_debug("⚠ אי אפשר לשמור עכשיו, כנראה הכונן מנותק. אפשר להמשיך לדבר, והשיחות יישמרו כשהוא יחזור." if waits
                            else "✔ הכונן חזר, והכול נשמר.")

    def _save_later(self):
        try:
            self._save_waiting()
        finally:
            self.after(SAVE_AGAIN, self._save_later)

    def _shown_mac(self):
        """הטלפון שרואים את הנתונים שלו: המחובר, ואם אין - האחרון שהיה מחובר."""
        going = self._next or (self._target if self._busy == "connect" else None)
        return (mac_from_id(going[0]) if going else "") or self._phone.mac or next(iter(self._settings["phones"]), "")

    def _filter_contacts(self, *_):
        self._refresh_contacts()

    def _refresh_contacts(self):
        q = self._search_var.get().strip().casefold()
        digits = clean_number(q)
        self._tree.delete(*self._tree.get_children())
        self._rows = {}
        for c in self._book.view(self._shown_mac()):
            if q in c["name"].casefold() or (digits and digits in clean_number(c["number"])):
                self._rows[self._tree.insert("", "end", values=(c["number"], c["name"]))] = c

    def _selected(self):
        return self._rows.get(next(iter(self._tree.selection()), ""))

    def _put_number(self, num):
        self._dial_buf.set(num)
        self._stale = num if self._call else ""         # הקשה לשלוחה לא נדבקת למספר שנבחר

    def _dial_contact(self, event):
        """לחיצה כפולה מחייגת, גם באמצע שיחה וגם כשהשורה כבר הייתה מסומנת והמספר כבר לא בשדה."""
        c = self._rows.get(self._tree.identify_row(event.y))
        if c:
            self._put_number(c["number"])
            self._dial()

    def _pick_contact(self, _=None):
        if self._selected():
            self._put_number(self._selected()["number"])

    def _contact_form(self, title, name, number, done):
        w = self._form = ctk.CTkToplevel(self)
        w.iconbitmap(ICON_PATH)
        w.title(title)
        w.geometry("340x230")
        w.configure(fg_color=C_PANEL)
        w.attributes("-topmost", True)
        e = []
        for label, val in (("שם", name), ("מספר טלפון", number)):
            ctk.CTkLabel(w, text=label, font=FONT_LABEL, text_color=C_SUBTEXT).pack(anchor="e", padx=24, pady=(10, 0))
            x = ctk.CTkEntry(w, font=(FONT_HE, 13), justify="right", fg_color=C_CARD, border_color=C_BORDER)
            x.insert(0, val)
            x.pack(fill="x", padx=24)
            e.append(x)

        def ok(_=None):
            name, n = e[0].get().strip(), clean_number(e[1].get())
            if n:
                w.destroy()
                done(name or n, n)
                self._refresh_contacts()
                self._refresh_calls()
        Button(w, text="שמור", command=ok, fg_color=C_ACCENT, font=FONT_TITLE).pack(pady=16)
        w.bind("<Return>", ok)
        w.bind("<Control-KeyPress>", self._shortcut)
        w.after(200, e[0].focus_set)
        w.entries, w.ok = e, ok

    def _add_contact(self):
        mac = self._shown_mac()
        self._contact_form("הוספת איש קשר", "", self._dial_buf.get(), lambda n, num: self._book.add(mac, n, num))

    def _edit_contact(self):
        c, mac = self._selected(), self._shown_mac()
        if c:
            self._contact_form("עריכת איש קשר", c["name"], c["number"],
                               lambda n, num: self._book.change(mac, c, n, num))

    def _delete_contact(self):
        c = self._selected()
        if c and messagebox.askyesno("מחיקת איש קשר", f"למחוק את {c['name']} מהרשימה במחשב?\n"
                                     "בטלפון עצמו הוא יישאר."):
            self._book.change(self._shown_mac(), c)
            self._refresh_contacts()

    def _fetch(self, cmd):
        """משיכה שהמשתמש ביקש; כאן כן מודיעים על כישלון."""
        if self._phone.mode != "windows" or not self._phone.mac:
            messagebox.showwarning("אין טלפון מחובר", "חבר קודם את הטלפון.")
            return
        self._quiet_sync = False
        self._add_debug("קורא מהטלפון… אם מופיעה בו בקשת אישור, אשר אותה.")
        todo = ["phonebook", "calls"] if cmd == "phonebook" else [cmd]
        self._read_phone(todo + [c for c in self._todo if c not in todo])

    def _import_phone(self):
        self._fetch("phonebook")

    def _import_file(self):
        path = filedialog.askopenfilename(title="קובץ אנשי קשר", filetypes=[("אנשי קשר", "*.vcf")])
        if path:
            with open(path, "rb") as fh:
                n = self._book.import_phone(self._shown_mac() or "file", fh.read())
            if not self._shown_mac():
                # אין עדיין טלפון מוכר: מופיעים בכל הטלפונים
                p = self._book.data["phones"].pop("file", None)
                general = self._book.data["general"]
                general += [c for c in (p["phone"] if p else []) if c not in general]
                self._book.save()
            self._add_debug(f"✔ נקראו {n} אנשי קשר מהקובץ" if n else "✗ לא נמצאו אנשי קשר בקובץ")
            self._refresh_contacts()

    def _refresh_calls(self):
        mac = self._shown_mac()
        names, rows = {}, []
        for c in self._book.calls(mac):
            num = c["number"]
            if num not in names:
                names[num] = self._book.find(num, mac)
            rows.append({**c, "name": names[num] or c["name"] or num or "מספר חסוי", "key": names[num] or norm(num) or c["name"]})
        self._calls_view.show(rows, mac)

    def _click_outside(self, event):
        if not str(event.widget).startswith(str(self._calls_view)):
            self._calls_view.close()

    def _pick_call(self, num):
        if num:
            self._put_number(num)

    def _phone_name(self, mac):
        return next((n for i, n in self._devices if mac_from_id(i) == mac), "") or self._book.phone_name(mac)

    def _transfer_failed(self, m):
        cmd = m["cmd"]
        if not self._sent or not self._todo or self._todo[0] != cmd:
            return                                  # תשובה מאוחרת מהטלפון הקודם
        if m["code"] == "busy":                     # עוד מסיים לקרוא משהו אחר; ננסה שוב לבד
            self._sent = False
            self._read_later(1500)
            return
        self._read_done(cmd)                        # וממשיכים לבא בתור, אולי הוא כן מותר
        text = {"phonebook": "הטלפון לא נתן לקרוא את אנשי הקשר. אפשר לייצא אותם בטלפון לקובץ vcf ולבחור \"ייבא מקובץ\".",
                "calls": "הטלפון לא נתן לקרוא את השיחות האחרונות."}.get(cmd, m["message"])
        self._add_debug(f"⚠ {text} ({m['code'] or m['message']})")
        if not self._quiet_sync:
            self._alert(messagebox.showwarning, "לא הצליח", text)

    # ── ליד השעון ──
    def _tell_old_windows(self, missing=False):
        """הודעה קופצת פעם אחת בלבד, ושורה בתחתית החלון בכל הפעלה. missing: Windows עצמו אמר שהחלק חסר."""
        if self._old_told or not (missing or setup_bridge.old_windows()):
            return
        self._old_told = True
        log.warning("old windows: build %s", sys.getwindowsversion().build)
        self._add_debug("⚠ ב-Windows הזה אי אפשר לדבר דרך המחשב. צריך Windows 11.")
        if not self._settings.get("told_old_windows"):
            self._settings["told_old_windows"] = True
            self._save_settings()
            self._alert(messagebox.showwarning, "צריך Windows 11", setup_bridge.OLD_WINDOWS)

    # ── עדכונים ──
    def _check_updates(self):
        """בהפעלה, ואחר כך כל דקה."""
        self.after(CHECK_EVERY, self._check_updates)
        if updater.enabled():
            self._check_now()

    def _check_now(self, tell=None):
        """tell(טקסט, צבע) - רק בבדיקה ידנית."""
        self._check_note = tell or self._check_note
        if self._checking:
            return
        self._checking = True

        def work():
            try:
                out = updater.check(), ""
            except Exception as exc:        # אין אינטרנט, או שהאתר חסום
                out = None, f"{type(exc).__name__}: {exc}"
            self._eq.put(("do", lambda: self._checked(*out)))
        threading.Thread(target=work, daemon=True).start()

    def _checked(self, new, err):
        self._checking = False
        tell, self._check_note = self._check_note, None
        if err:
            if tell or not self._check_failed:          # ביומן פעם אחת, לא כל דקה
                log.warning("update check: %s", err)
            self._check_failed = True
            if tell:
                tell("לא הצלחתי לבדוק. אולי אין אינטרנט, או שהאתר GitLab חסום.", C_RED)
            return
        self._check_failed = False
        if self._getting or self._new_file:
            if tell:
                tell("העדכון כבר בדרך.", C_GREEN)
            return
        self._new = new
        if tell:
            tell(f"יש גרסה חדשה: {updater.short(new['version'])}" if new else "✔ זו הגרסה החדשה ביותר.", C_GREEN)
        self._show_update()

    def _show_update(self):
        if not self._new:
            self._btn_update.pack_forget()
            return
        name = updater.short(self._new["version"])
        self._btn_update.configure(text=f"\u202b⬇ יש עדכון: גרסה {name}\u202c", state="normal")
        self._btn_update.pack(side="left", padx=(12, 0))
        if self._new_told != name and not self._call:       # לא קופצים באמצע שיחה
            self._new_told = name
            log.info("new version %s", name)
            self._tray.set_tip(self._tray.tip, f"יש גרסה חדשה: {name}. לחץ כאן, ואז על הכפתור הירוק למעלה.")

    def _tell_update(self, text):
        self._add_debug(text)
        self._tray.set_tip(self._tray.tip, text)

    def _update_now(self):
        new = self._new
        if not new or self._getting or self._new_file:
            return
        notes = f"מה חדש:\n{new['notes']}\n\n" if new["notes"] else ""
        if not messagebox.askyesno("עדכון התוכנה", f"לעדכן לגרסה {updater.short(new['version'])}?\n\n{notes}"
                                   "התוכנה תיסגר לכמה שניות ותיפתח מחדש.\nאנשי הקשר, ההגדרות והצלצול נשארים."):
            return
        if self._getting or self._new_file:
            return
        self._getting = True
        self._btn_update.configure(state="disabled", text="מוריד…")
        seen = [0]

        def progress(p):
            if p > seen[0]:
                seen[0] = p
                self._eq.put(("do", lambda: self._getting and self._btn_update.configure(text=f"\u202bמוריד… {p}%\u202c")))

        def work():
            try:
                path = updater.download(new, progress)
            except Exception as exc:
                log.warning("update download: %s: %s", type(exc).__name__, exc)
                path = ""
            self._eq.put(("do", lambda: self._downloaded(path)))
        threading.Thread(target=work, daemon=True).start()

    def _downloaded(self, path):
        self._getting = False
        if not path:
            self._show_update()
            self._alert(messagebox.showerror, "העדכון לא ירד", "ההורדה לא הושלמה. הגרסה הנוכחית ממשיכה לעבוד.\nבדוק שיש אינטרנט ונסה שוב.")
            return
        self._new_file = path
        self._swap_when_free()

    def _swap_when_free(self):
        """לא סוגרים את התוכנה באמצע שיחה."""
        if self._call:
            self._btn_update.configure(text="העדכון יותקן אחרי השיחה")
            self.after(1000, self._swap_when_free)
            return
        try:
            updater.start(self._new_file, self.state() == "withdrawn")
        except OSError as exc:              # למשל אנטי-וירוס שחסם
            log.error("update start: %s", exc)
            self._new_file = ""
            self._show_update()
            self._alert(messagebox.showerror, "העדכון לא הותקן", "Windows לא נתן להפעיל את הקובץ החדש. הגרסה הנוכחית ממשיכה לעבוד.")
            return
        log.info("closing for the update to %s", self._new["version"])
        self.on_close()

    def _tray_menu(self):
        auto = [] if install.portable() else [(2, "הפעל עם Windows", install.autostart())]
        return [(1, "פתח וחייג", False), (4, "הגדרות", False), (5, "הקלטות שיחות", False), *auto, (0, None, False), (3, "יציאה", False)]

    def _tray_event(self, e):
        if e == "toggle":
            if tray.in_view(self.winfo_id()):
                self._close_options()
                self.withdraw()
                return
            e = "show"
        if e == "show" or e == ("menu", 1):
            self.deiconify()
            if self.state() != "zoomed":
                self.state("normal")
            self.lift()
            self.focus_force()
        elif e == ("menu", 2):
            install.autostart(not install.autostart())
        elif e == ("menu", 5):
            os.makedirs(recorder.FOLDER, exist_ok=True)
            os.startfile(recorder.FOLDER)
        elif e == ("menu", 4):
            self._open_options()
        elif e in ("quit", ("menu", 3)):
            self.on_close()

    def _to_tray(self):
        self.withdraw()
        if not self._told_tray:
            self._told_tray = True
            self._tray.set_tip(self._tray.tip, "התוכנה ממשיכה לעבוד כאן, ליד השעון. לסגירה מלאה: לחיצה ימנית ← יציאה.")

    def _save_log(self):
        path = filedialog.asksaveasfilename(parent=self._options_win, title="שמירת היומן", initialfile="log.txt", defaultextension=".txt")
        if path:
            shutil.copyfile(LOG_PATH, path)

    # ── הקלטה ──
    def _toggle_record(self):
        if self._recorder.active:
            self._recorder.stop()
        elif self._call and self._call["status"] == "Talking":
            self._recorder.start(self._call["name"] or self._call["number"] or "מספר חסוי", self._muted)
        else:
            self._add_debug("אפשר להקליט אחרי שהשיחה נענית.")

    def _record_event(self, kind, what, heard=True):
        if kind == "started":
            self._rec_since = time.monotonic()
            self._add_debug("✔ ההקלטה התחילה")
            if not self._call:              # השיחה הסתיימה בינתיים
                self._recorder.stop()
        else:
            self._rec_since = None
            if kind == "failed":
                self._add_debug(f"✗ ההקלטה לא הצליחה ({what})")
                self._tray.set_tip(self._tray.tip, "ההקלטה לא הצליחה.")
            else:
                self._add_debug(f"✔ ההקלטה נשמרה: {os.path.basename(what)}" if heard else "⚠ ההקלטה נשמרה, אבל הצד השני לא נקלט בה")
                self._tray.set_tip(self._tray.tip, "ההקלטה נשמרה. לפתיחה: לחיצה ימנית כאן ← הקלטות שיחות." if heard
                                   else "ההקלטה נשמרה, אבל הצד השני לא נקלט בה.")
        self._show_record()
        if self._call and self._popup.shown:
            self._show_popup()

    def _show_record(self):
        on = self._rec_since is not None
        self._btn_record.configure(
            text=f"⏹ עצור הקלטה  {length(int(time.monotonic() - self._rec_since))}" if on else "⏺ הקלט שיחה",
            fg_color=C_END if on else C_BTN)

    def _popup_mute(self):
        if self._call and self._call["status"] == "Incoming":
            self._ring_muted = not self._ring_muted     # בזמן צלצול: משתיק את הצלצול, ולחיצה שנייה מחזירה
            if self._ring_muted:
                self._ringer.stop()
            else:
                self._ringer.start(self._announcement())
            self._show_popup()
        else:
            self._toggle_mute()

    def _toggle_mute(self):
        if self._phone.mode != "windows" or not self._phone.call_status:
            return
        self._set_muted(not self._muted)
        threading.Thread(target=self._phone.mute, args=(self._muted,), daemon=True).start()

    def _set_muted(self, on):
        self._muted = on
        self._btn_mute.configure(
            text="בטל השתקה" if on else "השתק מיקרופון",
            fg_color=C_END if on else C_BTN)
        self._recorder.mute(on)
        if self._call:
            self._show_popup()

    def _command_failed(self, cmd):
        if cmd in ("mute", "unmute") and self._call and self._muted == (cmd == "mute"):
            self._set_muted(cmd != "mute")          # להראות את המצב האמיתי של המיקרופון
        self._add_debug("✗ " + FAILED[cmd])
        if self.state() not in ("normal", "zoomed"):
            self._tray.set_tip(self._tray.tip, FAILED[cmd])

    # ── חלון הגדרות ─────────────────────────────────────────────────
    def _open_options(self):
        if self._options_win and self._options_win.winfo_exists():
            self._options_win.lift()
            return
        w = self._options_win = ctk.CTkToplevel(self)
        w.iconbitmap(ICON_PATH)
        w.title("הגדרות")
        w.geometry("830x480")
        w.resizable(False, False)
        w.configure(fg_color=C_PANEL)
        w.attributes("-topmost", True)
        kw = dict(fg_color=C_BTN, hover_color=C_BTN_HOV, font=FONT_LABEL, height=32, corner_radius=6)

        w.shut = Button(w, text="סגור", command=self._close_options, fg_color=C_ACCENT, font=FONT_TITLE)
        w.shut.pack(side="bottom", pady=(4, 14))
        w.right, w.left = (ctk.CTkFrame(w, fg_color="transparent", width=410) for _ in range(2))
        w.right.pack(side="right", fill="both", expand=True)
        w.left.pack(side="left", fill="both", expand=True)
        col = w.right

        def choice(text, values, value, command, top):
            r = ctk.CTkFrame(col, fg_color="transparent")
            r.pack(fill="x", padx=24, pady=(top, 0))
            ctk.CTkLabel(r, text=text, font=(FONT_HE, 13), text_color=C_TEXT).pack(side="right")
            b = ctk.CTkSegmentedButton(r, values=values, command=command, font=(FONT_HE, 13), height=28,
                                       selected_color=("#9dbdf8", C_ACCENT[1]), selected_hover_color=("#8bb0f5", C_BLUE_HOV[1]), text_color=(C_TEXT[0], "#DCE4EE"), unselected_color=C_BTN, unselected_hover_color=C_BTN_HOV, fg_color=C_BTN)
            b.pack(side="left")
            b.set(value)
            return b

        def title(text, top):
            ctk.CTkLabel(col, text=text, font=(FONT_HE, 15, "bold"), text_color=C_TEXT).pack(anchor="e", padx=24, pady=(top, 4))

        def note(text=""):
            lbl = ctk.CTkLabel(col, text=f"\u202b{text}\u202c" if text else "", font=FONT_LABEL, text_color=C_SUBTEXT, wraplength=380, justify="right")
            lbl.pack(anchor="e", padx=24)
            return lbl

        w.theme = choice("מראה", [*THEMES], next((k for k, v in THEMES.items() if v == self._settings["theme"]), "כהה"), self._choose_theme, 14)

        title("צלצול", 8)
        w.ring = StringVar(value=self._settings["ring_name"])
        w.menu = ctk.CTkOptionMenu(col, variable=w.ring, values=[*ringer.builtin(), FROM_FILE], command=self._choose_ring,
                                   font=(FONT_HE, 13), dropdown_font=(FONT_HE, 12), fg_color=C_CARD, button_color=C_BTN,
                                   button_hover_color=C_BTN_HOV, text_color=(C_TEXT[0], "#DCE4EE"), height=34, anchor="e", dynamic_resizing=False)
        w.menu.pack(fill="x", padx=24, pady=4)
        row = ctk.CTkFrame(col, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=2)
        Button(row, text="▶ השמע", command=self._ringer.try_ring, **kw).pack(side="right", expand=True, fill="x", padx=4)
        Button(row, text="■ עצור", command=self._stop_trying, **kw).pack(side="right", expand=True, fill="x", padx=4)
        w.ring_note = note("הצליל נשמר בתוך התוכנה, גם אם תמחק את הקובץ מהמחשב.")

        title("הקראת שם המתקשר", 8)
        w.announce = StringVar(value=self._settings["announce"])
        for value, text in ANNOUNCE:
            r = ctk.CTkFrame(col, fg_color="transparent")
            r.pack(fill="x", padx=24, pady=1)
            ctk.CTkRadioButton(r, text="", variable=w.announce, value=value, command=self._choose_announce,
                               width=24, fg_color=C_ACCENT).pack(side="right")
            lbl = ctk.CTkLabel(r, text=text, font=(FONT_HE, 13), text_color=C_TEXT)
            lbl.pack(side="right", padx=6)
            lbl.bind("<Button-1>", lambda e, v=value: (w.announce.set(v), self._choose_announce()))
        Button(col, text="נסה הקראה", command=self._try_speech, **kw).pack(fill="x", padx=24, pady=(8, 2))
        w.say_note = note()

        col = w.left
        title("מענה לשיחה במקש", 14)
        r = ctk.CTkFrame(col, fg_color="transparent")
        r.pack(fill="x", padx=24, pady=(0, 2))
        ctk.CTkLabel(r, text="המקש שעונה", font=(FONT_HE, 13), text_color=C_TEXT).pack(side="right")
        w.key = Button(r, text="", command=self._pick_key, width=170, **{**kw, "font": (FONT_HE, 13)})
        w.key.pack(side="left")
        w.no_key = Button(r, text="בטל", command=lambda: self._set_answer_key(None), width=52, **kw)
        w.no_key.pack(side="left", padx=6)
        w.key_note = note(" ")
        self._show_key()

        title("הקשות בזמן שיחה", 10)
        w.keys = choice("קצב השליחה", [*KEY_GAPS][::-1], self._settings["key_speed"] if self._settings["key_speed"] in KEY_GAPS else "רגיל",
                        self._choose_keys, 0)
        w.keep = choice("אחרי ניתוק", [*KEEP_KEYS][::-1], "להשאיר" if self._settings["keep_keys"] else "להסיר", self._choose_keep, 6)

        title("בדיקת תקלות", 14)
        r = ctk.CTkFrame(col, fg_color="transparent")
        r.pack(fill="x", padx=24, pady=2)
        w.tech = ctk.CTkCheckBox(r, text="", width=24, fg_color=C_ACCENT, command=self._choose_tech)
        w.tech.pack(side="right")
        if self._settings["show_tech"]:
            w.tech.select()
        lbl = ctk.CTkLabel(r, text="להציג פרטים טכניים בתחתית החלון", font=(FONT_HE, 13), text_color=C_TEXT)
        lbl.pack(side="right", padx=6)
        lbl.bind("<Button-1>", lambda e: w.tech.toggle())
        Button(col, text="שמור יומן לבדיקה", command=self._save_log, **kw).pack(fill="x", padx=24, pady=(6, 2))

        title("עדכונים", 14)
        Button(col, text="בדוק אם יש עדכון", command=self._check_by_hand, **kw).pack(fill="x", padx=24, pady=(2, 2))
        w.update_note = note(f"הגרסה שלך: {updater.short(setup_bridge.VERSION)}")

        w.protocol("WM_DELETE_WINDOW", self._close_options)

    def _close_options(self):
        if self._options_win and self._options_win.winfo_exists():
            self._stop_trying()
            self._options_win.destroy()

    def _check_by_hand(self):
        w = self._options_win

        def tell(text, color):
            if w.winfo_exists():
                w.update_note.configure(text=f"\u202b{text}\u202c", text_color=color)
        tell("בודק…", C_SUBTEXT)
        self._check_now(tell)

    def _stop_trying(self):
        if not self._ring_flash:        # לא לעצור צלצול של שיחה אמיתית
            self._ringer.stop()

    def _choose_ring(self, name):
        w = self._options_win
        path = ringer.builtin().get(name)
        if name == FROM_FILE:
            path = filedialog.askopenfilename(
                parent=w, title="בחר צליל", filetypes=[("קובצי שמע", "*.mp3 *.wav *.m4a *.wma *.aac *.flac"), ("הכול", "*.*")])
            name = os.path.splitext(os.path.basename(path))[0] if path else ""
        w.ring.set(self._settings["ring_name"])
        if not path:
            return
        self._stop_trying()
        w.ring_note.configure(text="שומר את הצליל…", text_color=C_SUBTEXT)

        def done(ok):
            if ok:
                self._settings["ring_name"] = name
                self._save_settings()
            if w.winfo_exists():
                w.ring.set(self._settings["ring_name"])
                w.ring_note.configure(
                    text="\u202b✔ נשמר בתוך התוכנה, ויישאר גם אם תמחק את הקובץ מהמחשב.\u202c" if ok else
                    "\u202bלא הצלחתי לקרוא את הקובץ הזה. הצלצול הקודם נשאר.\u202c", text_color=C_GREEN if ok else C_RED)
                if ok and not self._ring_flash:
                    self._ringer.try_ring()
        self._ringer.choose(path, done)

    # ── מקש המענה ──
    def _show_key(self, note=""):
        w, key = self._options_win, self._answer_key()
        w.unbind("<KeyPress>")
        w.key.configure(text=f"\u202a{hotkey.name(key)}\u202c" if key else "ללא, לחץ לבחירה", fg_color=C_BTN)
        note = note or ("בזמן צלצול גם הקלדה רגילה במקש הזה תענה לשיחה." if key and hotkey.typing(key) else
                        "עונה מכל מקום במחשב, ורק כשהטלפון מצלצל." if key else "אפשר לבחור כל מקש, למשל F9.")
        w.key_note.configure(text=f"\u202b{note}\u202c")

    def _pick_key(self):
        w = self._options_win
        w.key.configure(text="לחץ עכשיו על המקש…", fg_color=C_HELD)
        w.key_note.configure(text="\u202bאפשר גם צירוף, למשל Ctrl עם מקש. Esc לביטול.\u202c")
        w.focus_force()
        w.bind("<KeyPress>", self._key_picked)

    def _key_picked(self, event):
        if event.keycode in hotkey.MODIFIERS:           # מחכים למקש שיבוא אחרי Ctrl, Alt או Shift
            return "break"
        key = (event.state & 4 and hotkey.CTRL) | (event.state & 0x20000 and hotkey.ALT) | (event.state & 1 and hotkey.SHIFT), event.keycode
        if event.keycode == hotkey.ESC:
            self._show_key()
        elif not hotkey.valid(key) or not hotkey.free(key):
            self._show_key("המקש הזה תפוס על ידי תוכנה אחרת. בחר מקש אחר.")
        else:
            self._set_answer_key(key)
        return "break"

    def _set_answer_key(self, key):
        self._settings["answer_key"] = list(key) if key else None
        self._save_settings()
        self._popup.key = self._answer_key()
        self._show_key()

    def _choose_theme(self, name):
        self._settings["theme"] = THEMES[name]
        self._save_settings()
        _use_theme(self._settings["theme"])
        self._style_lists()
        self._calls_view.recolor()
        if self._call and self._popup.shown:
            self._show_popup()

    def _choose_keys(self, name):
        self._settings["key_speed"] = name
        self._save_settings()
        self._phone.key_gap = KEY_GAPS[name]

    def _choose_keep(self, name):
        self._settings["keep_keys"] = KEEP_KEYS[name]
        self._save_settings()

    def _choose_tech(self):
        self._settings["show_tech"] = bool(self._options_win.tech.get())
        self._save_settings()
        self._show_tech()

    def _choose_announce(self):
        self._settings["announce"] = self._options_win.announce.get()
        self._save_settings()

    def _try_speech(self):
        w = self._options_win
        if self._ring_flash:
            return
        w.say_note.configure(text="")

        def failed():
            if w.winfo_exists():
                w.say_note.configure(text_color=C_RED, text="ב-Windows הזה אין קול עברי. אפשר להוסיף אותו בהגדרות Windows: "
                                     "זמן ושפה ← דיבור ← הוספת קולות ← עברית. עד אז התוכנה תצלצל כרגיל.")
        self._ringer.try_speech("שיחה נכנסת מסבא", failed)

    def _open_sound(self):
        # לשונית "תקשורת"/"השמעה" בחלון הקול הישן, שם בוחרים ברירת מחדל לתקשורת
        subprocess.Popen(["control.exe", "mmsys.cpl,,0"])

    def _add_debug(self, text: str):
        log.info("ui: %s", text)
        ts = datetime.now().strftime("%H:%M:%S")
        self._debug_box.insert("end", f"\u202b{ts}  {text}\u202c\n", "rtl")
        self._debug_box.see("end")
        # שורה אחת קצרה למשתמש, רק כשיש מה לומר לו; פרטים בסוגריים נשארים ללוח הטכני
        if re.match(r"[✔✗⚠]\s+[א-ת]|קורא|רגע|אפשר|מתקין", text):
            self._notice.configure(text=f"\u202b{re.sub(r' [(][^()]*[)]$', '', text)}\u202c",
                                   text_color=C_AMBER if text[0] in "✗⚠" else C_SUBTEXT)
            if self._notice_job:
                self.after_cancel(self._notice_job)
            self._notice_job = self.after(8000, lambda: self._notice.configure(text=""))

    # ── צלצול מהבהב ─────────────────────────────────────────────────
    def _start_ring(self):
        self._ring_flash = True
        self._ring_muted = False
        text = self._announcement()
        # לפעמים המספר מגיע רגע אחרי תחילת הצלצול. בלי מספר מחכים לו קצת, כדי להקריא את השם הנכון
        if self._call["number"] or self._settings["announce"] == "off":
            self._ringer.start(text)
        else:
            self.after(900, lambda: self._ring_flash and not self._ring_muted and self._ringer.text != self._announcement()
                       and self._ringer.start(self._announcement()))
        self._flash()

    def _announcement(self):
        k = self._call
        if k["name"]:
            return "שיחה נכנסת מ" + ("" if "א" <= k["name"][0] <= "ת" else "-") + k["name"]
        return "שיחה נכנסת ממספר " + ("לא מוכר" if k["number"] else "חסוי")

    def _flash(self):
        if not self._ring_flash:
            return
        cur = self._lbl_call_state.cget("fg_color")
        nxt = C_FLASH if cur != C_FLASH else C_PANEL
        self._lbl_call_state.configure(fg_color=nxt)
        self._ring_job = self.after(500, self._flash)

    def _stop_ring(self):
        if self._ring_flash:
            self._ringer.stop()
            self._ringer.text = ""
        self._ring_flash = False
        if self._ring_job:
            self.after_cancel(self._ring_job)
            self._ring_job = None
        self._lbl_call_state.configure(fg_color="transparent")

    # ══════════════════════════════════════ תור אירועים ══════════════

    def _poll_events(self):
        try:
            while True:
                event, data = self._eq.get_nowait()
                try:
                    self._handle(event, data)
                except Exception:           # תקלה באירוע אחד לא עוצרת את התוכנה
                    log.exception("event %s", event)
        except queue.Empty:
            pass
        finally:
            self.after(25 if self._call else 80, self._poll_events)       # בזמן שיחה מגיבים מהר יותר

    def report_callback_exception(self, kind, value, tb):
        log.error("window", exc_info=(kind, value, tb))

    def _handle(self, event, data):
        if event == "scan_done":
            same, self._devices = self._dev_rows and self._devices == data, data or []
            self._auto_later(300)
            if not same:
                self._fill_devices("לא נמצא טלפון עם דיבורית.\nצמד אותו בהגדרות הבלוטוס של Windows.")
            if self._installed or not self._setup_done:
                self._btn_scan.configure(state="normal", text="⟳ סרוק")

        elif event == "need_setup":
            if not self._setup_done:
                self._setup_done = True
                self._first_setup()

        elif event == "registered":
            self._setup_finished(data)

        elif event == "scan_failed":
            if self._setup_done and not self._installed:
                return
            self._btn_scan.configure(state="normal", text="⟳ סרוק")
            if setup_bridge.MISSING in str(data):
                log.error("scan: %s", data)
                self._tell_old_windows(missing=True)
            elif not self._quiet_scan:
                self._add_debug(f"✗ הסריקה נכשלה: {data}")
            if self._settings["phones"]:
                self._rescan_later()

        elif event == "bridge_failed":
            if self._auto_now:
                self._auto_failed(data)
            else:
                self._show_failure(data)

        elif event == "popup":
            if data.startswith("key"):
                if self._phone.call_status in ("Talking", "Dialing"):
                    self._key_press(data[3:])
            else:
                {"answer": self._answer, "hangup": self._popup_hangup, "mute": self._popup_mute, "rec": self._toggle_record,
                 "dial": self._dial, "back": self._key_back, "paste": self._paste_number, "copy": self._copy_number,
                 "answerkey": self._answer_by_key}[data]()

        elif event == "record":
            self._record_event(*data)

        elif event == "do":
            data()

        elif event == "tray":
            self._tray_event(data)

        elif event == "phonebook":
            mac, raw = data
            n = self._book.import_phone(mac, raw, self._phone_name(mac))
            self._add_debug(f"✔ התקבלו {n} אנשי קשר מהטלפון" if n else "⚠ הטלפון ענה, אבל בלי אנשי קשר")
            self._refresh_contacts()
            self._refresh_calls()
            if mac == self._phone.mac:
                self._read_done("phonebook")

        elif event == "calls":
            # הסדר שבו הטלפון שלח, בלי מספרים ושמות: סוג השיחה והזמן
            log.info("calls as sent: %s", " ".join(f"{c['kind'][:1] or '?'}{c['time']}" for c in parse_vcards(data[1])[:60]))
            log.info("calls outline: %s", outline(data[1]))
            n = self._book.import_calls(*data)
            self._add_debug(f"✔ התקבלו {n} שיחות אחרונות")
            self._refresh_calls()
            if data[0] == self._phone.mac:
                self._read_done("calls")

        elif event == "transfer_failed":
            self._transfer_failed(data)

        elif event == "attempt":
            self._try_text = data
            if not self._auto_now:
                self._add_debug(f"{data}…")

        elif event == "soundcheck":
            text, color = {
                "Heard": ("🔊 יש קול במחשב", C_GREEN),
                "NotOnSpeaker": ("⚠ הקול הגיע מהטלפון אבל לא לרמקול. בדוק איזה רמקול נבחר ב-Windows", C_AMBER),
            }.get(data, ("⚠ עדיין לא נשמע קול מהטלפון", C_AMBER))
            self._lbl_audio_status.configure(text=text, text_color=color)
            self._add_debug(text)

        elif event == "link":
            state, name = data
            lost = state == "lost"
            self._lbl_status.configure(
                text="● החיבור נותק, מתחבר שוב…" if lost else f"\u202b● מחובר: {name}",
                text_color=C_AMBER if lost else C_GREEN)
            if self._lost_job:
                self.after_cancel(self._lost_job)
                self._lost_job = None
            if lost and self._call:
                self._show_call({"status": "Ended"})       # בלי קשר לטלפון אין מה להציג
            if lost:
                self._lost_job = self.after(LOST_WAIT, self._lost_too_long)
            self._add_debug("⚠ הטלפון התנתק, מנסה שוב" if lost else "✔ הטלפון חזר")

        elif event == "switched_once":
            if self._other and self._other["state"] == "held":
                self._add_debug("⚠ כדי לחזור לשיחה שבהמתנה, נתק את השיחה הנוכחית. היא תחזור לבד.")

        elif event == "sound_lost":
            if self._phone.connected and self._call and not self._stuck:
                self._stuck = True              # מתנתקים מהטלפון רק כשהשיחה תסתיים
                self._add_debug("⚠ הקול לא עובר למחשב. אפשר לנתק ולחייג מהטלפון עצמו.")
                self._alert(messagebox.showwarning, "הקול לא עובר למחשב",
                            "הקול נתקע. נתק את השיחה, והתוכנה תתנתק מהטלפון. אחר כך אפשר לדבר בטלפון עצמו.\n\n"
                            "קודם כדאי לבדוק שהטלפון משמיע שיחה באוזניית בלוטוס. אם גם שם אין קול, התקלה בטלפון.\n\n"
                            "אם באוזנייה יש קול:\n1. לסגור את דיבורית.\n"
                            "2. לכבות את הטלפון.\n"
                            "3. להפעיל מחדש את המחשב (התחל ← הפעלה מחדש).\n"
                            "4. להדליק את הטלפון, ורק אז לפתוח את דיבורית.")

        elif event == "repairing":
            if self._call:
                self._show_call({"status": "Ended"})
            self._lbl_status.configure(text="● מרענן את החיבור לטלפון…", text_color=C_AMBER)
            self._add_debug("⚠ השיחה לא עברה למחשב. מרענן את החיבור לטלפון")

        elif event == "repaired":
            self._lbl_status.configure(text=f"\u202b● מחובר: {data}", text_color=C_GREEN)
            self._add_debug("✔ החיבור לטלפון חודש")
            if self._todo:
                self._sent = False
                self._read_later(1500)

        elif event == "progress":
            self._lbl_status.configure(text=f"● {data}", text_color=C_AMBER)

        elif event == "dial_only_failed":
            self._show_failure(data)

        elif event == "connected":
            self._end_attempt()
            self._close_fail()
            self._add_debug(f"✔ מחובר: {data}")
            self._lbl_status.configure(
                text=f"\u202b● מחובר: {data}", text_color=C_GREEN)
            self._lbl_call_state.configure(
                text="מחובר — ממתין לשיחה", text_color=C_SUBTEXT)
            self._tray.set_tip(f"{APP_TITLE}: {data}")
            self._on_connected()

        elif event == "disconnected":
            if self._call:                  # החיבור נפל באמצע שיחה: לעצור גם את ההקלטה ולשמור את השיחה
                self._show_call({"status": "Ended"})
            if self._lost_job:
                self.after_cancel(self._lost_job)
                self._lost_job = None
            self._lbl_status.configure(text="● מנותק", text_color=C_RED)
            self._lbl_call_state.configure(text="מנותק", text_color=C_SUBTEXT)
            self._lbl_caller.configure(text="—")
            self._stop_reading()
            self._tray.set_tip(APP_TITLE)
            self._mark_devices()
            target, self._next = self._next, None
            if target:
                self._connect(target)
            elif self._auto:
                self._auto_later()

        elif event == "call":
            self._show_call(data)

        elif event == "debug":
            if not self._auto_now:
                self._add_debug(str(data))

        elif event == "error":
            self._add_debug(f"✗ שגיאה: {data}")
            self._alert(messagebox.showerror, "שגיאה", str(data))

        elif event == "failed":
            self._command_failed(data)

        elif event == "waiting":
            self._second_call(data)

    def _moved(self, k, c):
        """האם זו שיחה אחרת, ולא עדכון של אותה שיחה."""
        a, b = norm(k["number"]), norm(c.get("number", ""))
        return c.get("id") != k["id"] and a != b and bool(a and b or self._other or self._held)

    def _switch_call(self, c):
        """עברו לשיחה אחרת. הקודמת נשמרת בצד אם היא בהמתנה, ואחרת היא הסתיימה."""
        self._phone.clear_keys()
        held, number = self._held, norm(c.get("number", ""))
        back = held if held and (held["id"] == c.get("id") or norm(held["number"]) == number != "") else None       # אחרי חיבור מחדש ה-id חדש
        text = self._dial_buf.get()
        dialing = bool(number) and norm(text) == number         # המספר של השיחה החדשה נשאר עד שיענו
        if self._other and self._other["state"] in ("held", "joined"):
            self._call["typed"] = "" if dialing else text
            self._recorder.stop()
            self._held, self._call = self._call, back
        else:
            self._end_call()
            self._held, self._call = None if back else held, back
        self._dial_buf.set(text if dialing else back["typed"] if back else "")
        self._set_muted(c.get("muted") == "True")

    def _end_call(self):
        dialed, self._dialed = norm(self._dialed[0]), ("", 0.0)
        self._stop_ring()
        self._recorder.stop()
        self._lbl_call_state.configure(text="ממתין לשיחה", text_color=C_SUBTEXT)
        self._lbl_caller.configure(text="—")
        self._lbl_audio_status.configure(text="")
        self._muted = False
        self._btn_mute.configure(text="השתק מיקרופון", fg_color=C_BTN)
        self._popup.hide()
        if self._call:
            k, text = self._call, self._dial_buf.get()
            self._call = None               # קודם מסיימים, ורק אחר כך רושמים
            talked = k["talked"] or not k["incoming"]
            if norm(text) in (norm(k["number"]), dialed) or talked and not self._settings["keep_keys"]:
                self._dial_buf.set("")
            elif talked:                    # נשאר להופיע, עד ההקשה הבאה. מספר שהוקלד בזמן צלצול נשאר תמיד
                self._stale = text
            self._call_done(k)

    def _show_call(self, c):
        status, number = c["status"], c.get("number", "")
        if status == "Ended":
            held, self._other, self._held, self._answered = self._held, None, None, None
            if held:
                self._call_done(held)
            self._end_call()
            self._show_second()
            if self._stuck:
                self._stuck = False
                self._disconnect()
            return
        if self._call and self._moved(self._call, c):
            self._switch_call(c)
        if status != "Incoming":
            self._stop_ring()
        text, color = {
            "Incoming": ("📞 שיחה נכנסת", C_AMBER),
            "Dialing": ("מחייג…", C_ACCENT),
            "Talking": ("● שיחה פעילה", C_GREEN),
            "Held": ("בהמתנה", C_AMBER)}.get(status, (status, C_TEXT))
        if not self._call:
            came = "Incoming" in (status, c.get("direction")) or self._answered == norm(number)     # Windows לא תמיד אומר את הכיוון
            self._answered = None
            self._call = {"start": time.strftime("%Y%m%dT%H%M%S"), "incoming": came, "talked": False,
                          "mac": self._phone.mac, "number": "", "id": c.get("id"), "typed": ""}
        k = self._call
        k.update(status=status, text=text, number=number or k.get("number", ""), talked=k["talked"] or status == "Talking")
        k["id"] = c.get("id") or k["id"]
        k["name"] = self._book.find(k["number"], self._phone.mac)
        if status == "Talking":
            if "since" not in k:            # ענו: במקום המספר שחויג מופיע מה שמקישים
                self._dial_buf.set(k["typed"])
            k.setdefault("since", time.monotonic())
            self._next_tick(k)
        self._show_second()
        self._lbl_call_state.configure(text_color=color)
        self._show_state(k)
        self._lbl_audio_status.configure(
            text={"LocalDevice": "🔊 הקול במחשב", "RemoteDevice": "📱 הקול בטלפון"}
            .get(c.get("audio"), ""), text_color=C_SUBTEXT)
        if status == "Incoming" and not self._ring_flash:
            self._start_ring()
        elif status == "Incoming" and not self._ring_muted and self._settings["announce"] != "off" \
                and self._ringer.text and self._ringer.text != self._announcement():
            self._ringer.start(self._announcement())        # השם התברר באמצע הצלצול
        self._show_popup()

    def _second_call(self, m):
        """שיחה נוספת: מצלצלת (on), בהמתנה (held), מחוברת לוועידה (joined), נעשתה הראשית (taken) או הסתיימה (gone)."""
        state, old = m["state"], self._other
        if state in ("on", "held", "joined"):
            same = old and old["state"] == state
            self._other = {**(old if same else {}), "state": state, "number": m["number"]}
            if state == "joined" and not same:
                self._add_debug("✔ שתי השיחות מחוברות לשיחת ועידה.")
            if state == "on" and (not same or old["number"] != m["number"]):
                self._add_debug(f"⚠ שיחה ממתינה: {self._who(m['number'])}")
        else:
            self._other = None
            if state == "taken" and old and old["state"] == "on":
                self._answered = norm(old["number"])
            if state == "gone" and old:
                if old["state"] == "on":
                    self._book.add_call(self._phone.mac, old["number"], "MISSED", time.strftime("%Y%m%dT%H%M%S"))
                    self._refresh_calls()
                    if "refused" not in old:
                        self._tell_missed(old["number"], self._phone.mac)
                elif self._held:
                    held, self._held = self._held, None
                    self._call_done(held)
        self._show_second()
        if self._call:
            self._show_state(self._call)
            self._show_popup()

    def _show_second(self):
        """הכפתורים בחלון הראשי, לפי מה שהם יעשו עכשיו."""
        self._btn_dial_call.configure(text="📞 שיחה נוספת" if self._can_add() else "📞 חייג")
        if self._other and self._other["state"] == "held":
            who = self._who(self._other["number"])
            self._btn_held.configure(text=f"\u202b{'חזור אל' if self._phone.can_switch else 'בהמתנה:'} {who[:17] + '…' if len(who) > 18 else who}\u202c")
            self._two.grid()
        else:
            self._two.grid_remove()
        state = self._other["state"] if self._other else self._call["status"] if self._call else ""
        self._btn_answer.configure(text={"on": "✔ ענה לממתינה", "held": "⇄ החלף שיחה" if self._phone.can_switch else "⇄ כבר הוחלף", "Held": "↩ חזור לשיחה"}.get(state, "✔ ענה"))

    def _who(self, number):
        return self._book.find(number, self._phone.mac) or number or "מספר חסוי"

    def _tell_missed(self, number, mac):
        self._tray.set_tip(self._tray.tip, f"שיחה שלא נענתה: {self._book.find(number, mac) or number or 'מספר חסוי'}")

    def _show_popup(self):
        k, other = self._call, self._other
        text, name, number, second = k["text"], k["name"], k["number"] or "מספר חסוי", ""
        if other and other["state"] == "on":
            text, name, number, second = "שיחה ממתינה", self._who(other["number"]), f"בשיחה עם {name or number}", "answer"
        elif other and other["state"] == "joined":
            name, number = "שיחת ועידה", self._both()
        elif other:
            name, number, second = name or number, f"בהמתנה: {self._who(other['number'])}", "swap" if self._phone.can_switch else ""
        elif k["status"] == "Held":
            second = "back"
        self._popup.show(text, name, number, k["status"] == "Incoming",
                         self._ring_muted if k["status"] == "Incoming" else self._muted,
                         f"● {length(int(time.monotonic() - self._rec_since))}" if self._rec_since else "", second,
                         k["typed"] if k["status"] == "Dialing" else self._dial_buf.get(),
                         "dial" if self._can_add() else "")

    def _talk_tick(self, k):
        """מונה את זמן השיחה, גם בחלון הראשי וגם בחלונית."""
        if k is not self._call:
            return
        if k["status"] == "Talking":
            secs = int(time.monotonic() - k["since"])
            k["text"] = f"● שיחה פעילה  {length(secs)}"
            self._show_state(k)
            if self._popup.shown:
                self._show_popup()
            self._show_record()
        self._next_tick(k)

    def _show_state(self, k):
        """עם מי מדברים, מצב השיחה, ומה שהוקש לפני שענו."""
        joined = self._other and self._other["state"] == "joined"
        self._lbl_caller.configure(text="שיחת ועידה" if joined else k["name"] or k["number"] or "מספר חסוי")
        keys = f"   הוקש: \u202a{k['typed'][-16:]}\u202c" if k["typed"] and k["status"] == "Dialing" else ""
        self._lbl_call_state.configure(text=f"\u202b{k['text']}   {self._both() if joined else k['number'] if k['name'] else ''}{keys}\u202c")

    def _both(self):
        return " + ".join(self._who(x["number"]) for x in (self._call, self._other))

    def _next_tick(self, k):
        if self._talk_job:
            self.after_cancel(self._talk_job)
        self._talk_job = self.after(1000, self._talk_tick, k)

    def _call_done(self, k):
        mac = k["mac"]
        if mac:
            kind = ("RECEIVED" if k["talked"] else "MISSED") if k["incoming"] else "DIALED"
            secs = int(time.monotonic() - k["since"]) if "since" in k else 0
            self._book.add_call(mac, k["number"], kind, k["start"], secs)
            self._refresh_calls()
            if kind == "MISSED" and "refused" not in k:
                self._tell_missed(k["number"], mac)

    def on_close(self):
        self._stop_ring()
        self._recorder.stop(wait=True)
        self._tray.close()
        self._popup.close()
        self._phone.close()
        self._save_waiting()
        self.destroy()


def _use_theme(theme=None):
    """מראה בהיר או כהה, לפי מה שנשמר בהגדרות."""
    theme = theme or BTPhoneApp._load_settings()["theme"]
    ctk.set_appearance_mode("light" if theme == "light" else "dark")
    popup.set_light(theme == "light")


def _wizard(title, height):
    """חלון ההתקנה וההסרה: אייקון, שם ויוצר למעלה, ומתחת מה שמוסיפים."""
    _use_theme()
    root = ctk.CTk()
    root.title(title)
    root.geometry(f"460x{height}")
    root.resizable(False, False)
    root.configure(fg_color=C_PANEL)
    root.iconbitmap(ICON_PATH)
    root.pic = ctk.CTkImage(Image.open(os.path.join(os.path.dirname(ICON_PATH), "logo.png")), size=(84, 84))
    ctk.CTkLabel(root, text="", image=root.pic).pack(pady=(22, 6))
    ctk.CTkLabel(root, text=APP_TITLE, font=(FONT_HE, 26, "bold"), text_color=C_TEXT).pack()
    ctk.CTkLabel(root, text=install.CREDIT, font=(FONT_HE, 13, "bold"), text_color=C_ACCENT).pack()
    root.info = ctk.CTkLabel(root, text="", font=(FONT_HE, 13), text_color=C_TEXT, wraplength=400, justify="right")
    root.info.pack(padx=24, pady=(12, 6), anchor="e")
    root.say = lambda text: root.info.configure(text=f"\u202b{text}\u202c")
    root.box = ctk.CTkFrame(root, fg_color="transparent")
    root.box.pack(fill="x", padx=28)
    root.bar = ctk.CTkProgressBar(root, mode="indeterminate", progress_color=C_ACCENT, height=8)
    root.row = ctk.CTkFrame(root, fg_color="transparent")
    root.row.pack(side="bottom", pady=20)

    def tick(text, value):
        var = BooleanVar(root, value)
        r = ctk.CTkFrame(root.box, fg_color="transparent")
        r.pack(fill="x", pady=3)
        c = ctk.CTkCheckBox(r, text="", variable=var, width=24, fg_color=C_ACCENT)
        c.pack(side="right")
        lbl = ctk.CTkLabel(r, text=f"\u202b{text}\u202c", font=(FONT_HE, 13), text_color=C_TEXT)
        lbl.pack(side="right", padx=6)
        lbl.bind("<Button-1>", lambda e: c.toggle())
        return var

    def button(text, cmd, main=False):
        b = Button(root.row, text=text, command=cmd, height=40, width=150, font=(FONT_HE, 14, "bold"),
                          fg_color=C_ACCENT if main else C_BTN, hover_color=C_BLUE_HOV if main else C_BTN_HOV)
        b.pack(side="right", padx=6)
        return b

    def work(job, done):
        """מריץ ברקע עם פס התקדמות, ואז done(תוצאה)."""
        root.box.pack_forget()
        root.row.pack_forget()
        root.bar.pack(fill="x", padx=40, pady=14)
        root.bar.start()
        root.protocol("WM_DELETE_WINDOW", lambda: None)
        out = []

        def run():
            try:
                out.append(job())
            except Exception as exc:
                log.exception("wizard")
                out.append(str(exc) or type(exc).__name__)

        def check():
            if not out:
                return root.after(150, check)
            root.bar.stop()
            root.bar.pack_forget()
            root.protocol("WM_DELETE_WINDOW", root.destroy)
            for b in root.row.winfo_children():
                b.destroy()
            root.row.pack(side="bottom", pady=20)
            done(out[0])
        threading.Thread(target=run, daemon=True).start()
        check()
    root.tick, root.button, root.work = tick, button, work
    return root


def installer_window(auto=False):
    """מופיע כשפותחים את קובץ ההתקנה, ולא את התוכנה המותקנת."""
    update = os.path.exists(install.installed_exe())
    root = _wizard(("עדכון " if update else "התקנת ") + APP_TITLE, 440)
    text = "התוכנה תעודכן לגרסה החדשה. אנשי הקשר וההגדרות נשארים." if update else \
        "עונים ומחייגים מהמחשב, עם הקול ברמקול ובמיקרופון שלו."
    if setup_bridge.old_windows():
        text += "\n\n⚠ " + setup_bridge.OLD_WINDOWS
    root.say(text)
    # בעדכון מתחילים ממה שהמשתמש כבר בחר
    desktop = root.tick("קיצור דרך בשולחן העבודה", not update or os.path.exists(install.desktop_link()))
    start = root.tick("הפעלה אוטומטית עם Windows", not update or install.autostart())

    def open_app():
        # בלי זה, תוכנה ארוזה שמפעילה את עצמה משתמשת בתיקייה הזמנית של הקודמת
        subprocess.Popen([install.installed_exe()], env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        root.destroy()

    def done(err):
        if err:
            log.error("install: %s", err)
            root.say("ההתקנה לא הצליחה. " + err)
            root.button("נסה שוב", go, True)
            root.button("סגור", root.destroy)
        else:
            log.info("installed to %s", install.installed_exe())
            root.say("✔ ההתקנה הסתיימה. התוכנה תשב ליד השעון ותקפיץ חלונית כשמתקשרים.")
            root.button("הפעל עכשיו", open_app, True)
            root.button("סגור", root.destroy)

    def go():
        a, b = desktop.get(), start.get()
        root.say("מתקין…")
        root.work(lambda: install.install(a, b), done)
    root.button("עדכן" if update else "התקן", go, True)
    root.button("ביטול", root.destroy)
    if auto:
        root.after(100, go)
    return root


def uninstaller_window():
    root = _wizard("הסרת " + APP_TITLE, 410)
    root.say("להסיר את התוכנה מהמחשב? הקלטות של שיחות יישארו.")
    data = root.tick("למחוק גם את אנשי הקשר, השיחות וההגדרות", False)

    def done(err):
        root.say(f"ההסרה לא הושלמה. {err}" if err else "✔ התוכנה הוסרה מהמחשב.")
        root.button("סגור", root.destroy, True)
        if not err:
            install.delete_self()

    def go():
        all_data = data.get()
        root.say("מסיר…")
        root.work(lambda: install.uninstall(all_data), done)
    root.button("הסר", go, True)
    root.button("ביטול", root.destroy)
    return root


def main():
    if "--update" in sys.argv[:-1]:         # הקובץ החדש שהורד: מחליף את התוכנה ונסגר
        i = sys.argv.index("--update")
        updater.replace(sys.argv[i + 1], sys.argv[i + 2:])
        return
    if "--uninstall" in sys.argv:
        uninstaller_window().mainloop()
        return
    if install.needed():
        installer_window("--install" in sys.argv).mainloop()
        return
    if not tray.first_instance():
        if "--tray" not in sys.argv:
            tray.tell_running(tray.WM_SHOW, 10)
        return
    crash = _watch_crashes()
    log.info("start %s pid=%s pc up %d minutes", setup_bridge.VERSION, os.getpid(), diag.uptime())
    app = BTPhoneApp(hidden="--tray" in sys.argv)
    app.mainloop()
    log.info("closed normally")
    _closed_normally(crash)


if __name__ == "__main__":
    main()
