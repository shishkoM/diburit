"""חלונית שיחה מעוגלת שמחליקה מצד שמאל למטה, כמו במולטימדיה של רכב.

חלון Windows עצמאי עם שקיפות לכל פיקסל (שוליים חלקים וצל רך), ב-thread משלו,
כדי שהתנועה תהיה חלקה גם כשהתוכנה הראשית עסוקה."""
import ctypes
import functools
import logging
import threading
import time
from ctypes import wintypes as w

from PIL import Image, ImageDraw, ImageFilter

import hotkey
from tray import PROC, WNDCLASS, k32, u32

log = logging.getLogger("BTPhone")
g32 = ctypes.WinDLL("gdi32")
W, H, PAD = 470, 128, 26        # גוף החלונית, ושוליים לצל
BODY, EDGE, TEXT, SUB, AMBER = (22, 29, 51), (79, 142, 247), (238, 242, 251), (147, 163, 192), (245, 158, 11)
GREEN, RED, GRAY = (34, 197, 94), (239, 68, 68), (51, 65, 95)
LIGHT = {"BODY": (252, 253, 255), "EDGE": (37, 99, 235), "TEXT": (26, 35, 56), "SUB": (86, 101, 127), "AMBER": (180, 83, 9),
         "GREEN": (22, 163, 74), "RED": (220, 38, 38), "GRAY": (100, 116, 148)}
DARK = {k: globals()[k] for k in LIGHT}
SLIDE = .45                     # שניות
SCALE = .75                     # גודל החלונית; 1 = הגודל המקורי
SPOTS = {"answer": 210, "hangup": 138, "mute": 66}      # מרכזי הכפתורים בציר X
ICONS = {"answer": "\uE717", "hangup": "\uE778", "mute": "\uE74F", "pad": "\uE75F", "rec": "\uE7C8", "stop": "\uE71A", "swap": "\uE8AB",
         "dial": "\uE717", "back": "⌫"}
MORE = (24, 52, 13)             # כפתור ההרחבה הקטן: מרכז ורדיוס
KEYS = ("123", "456", "789", "*0#")
PANEL_W, TOOLS_H, PAD_H, GAP = 290, 104, 266, 8        # החלק הנפתח: שורת הכלים, והמקלדת מעליה
GROW = .22                      # שניות לפתיחת ההרחבה
CLASS, WM_WAKE = "KosherDialerPopup", 0x8001


class BMI(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("w", w.LONG), ("h", w.LONG), ("planes", w.WORD), ("bits", w.WORD)] + \
               [(n, w.DWORD) for n in ("comp", "img", "xp", "yp", "used", "imp")]


class BLEND(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ubyte) for n in ("op", "flags", "alpha", "fmt")]


P = ctypes.POINTER
for f, res, args in (
        (g32.CreateCompatibleDC, w.HDC, [w.HDC]), (g32.DeleteDC, w.BOOL, [w.HDC]),
        (g32.SelectObject, w.HANDLE, [w.HDC, w.HANDLE]), (g32.DeleteObject, w.BOOL, [w.HANDLE]),
        (g32.CreateDIBSection, w.HBITMAP, [w.HDC, P(BMI), w.UINT, P(ctypes.c_void_p), w.HANDLE, w.DWORD]),
        (g32.CreateFontW, w.HFONT, [ctypes.c_int] * 5 + [w.DWORD] * 8 + [w.LPCWSTR]),
        (g32.SetTextColor, w.DWORD, [w.HDC, w.DWORD]), (g32.SetBkMode, ctypes.c_int, [w.HDC, ctypes.c_int]),
        (u32.DrawTextW, ctypes.c_int, [w.HDC, w.LPCWSTR, ctypes.c_int, P(w.RECT), w.UINT]),
        (u32.UpdateLayeredWindow, w.BOOL, [w.HWND, w.HDC, P(w.POINT), P(w.SIZE), w.HDC, P(w.POINT), w.DWORD, P(BLEND), w.DWORD]),
        (u32.ShowWindow, w.BOOL, [w.HWND, ctypes.c_int]), (u32.IsWindowVisible, w.BOOL, [w.HWND]),
        (u32.GetDpiForWindow, w.UINT, [w.HWND]), (u32.LoadCursorW, w.HANDLE, [w.HINSTANCE, ctypes.c_void_p]),
        (u32.SetCursor, w.HANDLE, [w.HANDLE]), (u32.SetFocus, w.HWND, [w.HWND]), (u32.GetForegroundWindow, w.HWND, []),
        (u32.IsWindow, w.BOOL, [w.HWND]), (u32.GetKeyState, ctypes.c_short, [ctypes.c_int]),
        (u32.RegisterHotKey, w.BOOL, [w.HWND, ctypes.c_int, w.UINT, w.UINT]), (u32.UnregisterHotKey, w.BOOL, [w.HWND, ctypes.c_int]),
        (u32.SetWindowPos, w.BOOL, [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT])):
    f.restype, f.argtypes = res, args


class Surface:
    """תמונת 32 סיביות בזיכרון של Windows."""

    def __init__(self, width, height):
        self.w, self.h = width, height
        self.dc = g32.CreateCompatibleDC(None)
        bmi, bits = BMI(40, width, -height, 1, 32), ctypes.c_void_p()
        self.bmp = g32.CreateDIBSection(self.dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        self.old, self.bits = g32.SelectObject(self.dc, self.bmp), bits.value

    def free(self):
        g32.SelectObject(self.dc, self.old)
        g32.DeleteObject(self.bmp)
        g32.DeleteDC(self.dc)


def text_mask(text, width, height, px, bold=False, face="Segoe UI", center=False, shrink=()):
    """Windows מצייר את הטקסט (כולל סדר עברי נכון), ואנחנו לוקחים את הצורה כמסכת שקיפות."""
    s = Surface(width, height)
    flags = 0x20 | 0x4 | 0x800 | (0x1 if center else 0x2 | 0x20000)     # שורה אחת, ממורכז לגובה, מימין לשמאל
    for size in (px, *shrink):
        font = g32.CreateFontW(-size, 0, 0, 0, 700 if bold else 400, 0, 0, 0, 1, 0, 0, 4, 0, face)
        old = g32.SelectObject(s.dc, font)
        r = w.RECT(0, 0, width, height)
        u32.DrawTextW(s.dc, text, -1, ctypes.byref(r), flags | 0x400)
        last = r.right - r.left <= width or size == (px, *shrink)[-1]
        if last:
            g32.SetTextColor(s.dc, 0xFFFFFF)
            g32.SetBkMode(s.dc, 1)
            r = w.RECT(0, 0, width, height)
            u32.DrawTextW(s.dc, text, -1, ctypes.byref(r), flags | 0x8000)      # ... בסוף אם אין מקום
            g32.GdiFlush()
        g32.SelectObject(s.dc, old)
        g32.DeleteObject(font)
        if last:
            break
    im = Image.frombuffer("RGBX", (width, height), ctypes.string_at(s.bits, width * height * 4), "raw", "RGBX", 0, 1)
    s.free()
    return im.getchannel(1)


def panel_spots(keypad, extra="", typed=""):
    """מרכזי הכפתורים בחלק הנפתח, ביחס לפינה שלו: שם -> (x, y, רדיוס). extra: כפתור נוסף, dial או ריק."""
    top = PAD_H if keypad else 0
    out = {"pad": (PANEL_W * (.8 if extra else .7), top + 42, 25), "rec": (PANEL_W * (.2 if extra else .3), top + 42, 25)}
    if extra:
        out[extra] = (PANEL_W / 2, top + 42, 25)
    if keypad and typed:
        out["back"] = (30, 28, 15)
    if keypad:
        for r, row in enumerate(KEYS):
            for c, ch in enumerate(row):
                out["key" + ch] = (PANEL_W / 2 + (c - 1) * 80, 74 + r * 54, 23)
    return out


def set_light(on):
    """מראה בהיר או כהה. הציור הבא כבר בצבעים החדשים."""
    globals().update(LIGHT if on else DARK)
    draw.cache_clear()
    draw_panel.cache_clear()


@functools.lru_cache(64)
def draw_panel(keypad, typed, rec, hover="", k=1.0, extra=""):
    """החלק הנפתח. rec: טקסט זמן ההקלטה, או ריק כשלא מקליטים. extra: ראה panel_spots."""
    def px(n):
        return round(n * k)
    h, z = TOOLS_H + (PAD_H if keypad else 0), 4
    size = px(PANEL_W), px(h)

    def smooth(paint):
        m = Image.new("L", (size[0] * z, size[1] * z), 0)
        paint(ImageDraw.Draw(m))
        return m.resize(size, Image.LANCZOS)
    im = Image.new("RGBA", size, (*EDGE, 0))

    def lay(color, mask, pos=(0, 0)):
        top, a = Image.new("RGBA", size, (*color, 0)), Image.new("L", size, 0)
        a.paste(mask, pos)
        top.putalpha(a)
        im.alpha_composite(top)

    def box(inset):
        i = inset * k * z
        return smooth(lambda d: d.rounded_rectangle((i, i, size[0] * z - 1 - i, size[1] * z - 1 - i), 34 * k * z - i, fill=255))
    lay(EDGE, box(0))
    lay(BODY, box(1.6))
    spots = panel_spots(keypad, extra, typed)
    for color, tags in ((GRAY, [t for t in spots if t.startswith("key") or t == "back"]), (GREEN if extra == "dial" else EDGE, [extra] if extra else []), (EDGE if keypad else GRAY, ["pad"]), (RED if rec else GRAY, ["rec"])):
        for lit in (False, True):
            some = [spots[t] for t in tags if (t == hover) == lit]
            if some:
                def dots(d):
                    for x, y, r in some:
                        d.ellipse([v * k * z for v in (x - r, y - r, x + r, y + r)], fill=255)
                lay(tuple(c + (255 - c) // 4 for c in color) if lit else color, smooth(dots))
    white, faint, strong = (Image.new("L", size, 0) for _ in range(3))
    for tag, (x, y, r) in spots.items():
        side = px(50)
        icon = tag[3:] if tag.startswith("key") else ICONS["stop" if tag == "rec" and rec else tag]
        m = text_mask(icon, side, side, px(23 if tag.startswith("key") else 17 if tag == "back" else 20), tag.startswith("key"),
                      "Segoe UI" if tag.startswith("key") else "Segoe UI Symbol" if tag == "back" else "Segoe MDL2 Assets", True)
        white.paste(m, (px(x) - side // 2, px(y) - side // 2))
        if not tag.startswith("key") and tag != "back":
            label = {"pad": "מקלדת", "dial": "חייג" if keypad else "שיחה נוספת"}.get(tag) or rec or "הקלטה"
            faint.paste(text_mask(label, px(110), px(24), px(16), center=True), (px(x) - px(55), px(y + 29)))
    if keypad:
        if typed:
            strong.paste(text_mask("\u202a" + typed[-16:], px(PANEL_W - 50), px(34), px(22), True, center=True), (px(25), px(11)))
        else:
            faint.paste(text_mask("הקש מספרים לשלוחה", px(PANEL_W - 50), px(34), px(16), center=True), (px(25), px(11)))
    lay((255, 255, 255), white)
    lay(TEXT, strong)
    lay(SUB, faint)
    return im


@functools.lru_cache(16)
def draw(state, name, number, ringing, muted, second="", hover="", k=1.0, more=None):
    """מצייר את החלונית כתמונה שקופה. second: מה הכפתור הירוק עושה באמצע שיחה: answer / swap / back, או ריק."""
    def px(n):
        return round(n * k)
    size, z = (px(W + 2 * PAD), px(H + 2 * PAD)), 4
    box = [px(PAD), px(PAD), px(PAD) + px(W) - 1, px(PAD) + px(H) - 1]

    def smooth(paint):
        """מסכה בהגדלה פי 4 שמוקטנת בחזרה: שוליים חלקים."""
        m = Image.new("L", (size[0] * z, size[1] * z), 0)
        paint(ImageDraw.Draw(m))
        return m.resize(size, Image.LANCZOS)

    def pill(inset):
        i = inset * k * z
        a = (box[0] * z + i, box[1] * z + i, (box[2] + 1) * z - 1 - i, (box[3] + 1) * z - 1 - i)
        return smooth(lambda d: d.rounded_rectangle(a, (a[3] - a[1]) / 2, fill=255))

    im = Image.new("RGBA", size, (0, 0, 0, 0))
    outer = pill(0)
    shadow = Image.new("L", size, 0)
    shadow.paste(outer.point(lambda v: v * 150 // 255), (0, px(5)))
    im.paste((0, 0, 0, 255), mask=Image.new("L", size, 255))
    im.putalpha(shadow.filter(ImageFilter.GaussianBlur(px(8))))

    def lay(color, mask, pos=(0, 0)):
        top = Image.new("RGBA", size, (*color, 0))
        a = Image.new("L", size, 0)
        a.paste(mask, pos)
        top.putalpha(a)
        im.alpha_composite(top)

    lay(EDGE, outer)
    lay(BODY, pill(1.6))
    tags = ("answer", "hangup", "mute") if ringing or second else ("hangup", "mute")
    for tag in tags:
        color = {"answer": EDGE if second == "swap" else GREEN, "hangup": RED, "mute": RED if muted else GRAY}[tag]
        if tag == hover:
            color = tuple(c + (255 - c) // 4 for c in color)
        x, y, r = (PAD + SPOTS[tag]) * k * z, (PAD + 52) * k * z, 25 * k * z
        lay(color, smooth(lambda d: d.ellipse((x - r, y - r, x + r, y + r), fill=255)))
        cx, side = px(PAD + SPOTS[tag]), px(50)
        lay((255, 255, 255), text_mask(ICONS["swap" if tag == "answer" and second == "swap" else tag], side, side, px(21), face="Segoe MDL2 Assets", center=True),
            (cx - side // 2, px(PAD + 52) - side // 2))
        label = {"answer": {"swap": "החלף", "back": "חזור"}.get(second, "ענה"), "hangup": "דחה" if second == "answer" else "נתק", "mute": "מושתק" if muted else "השתק"}[tag]
        lay(SUB, text_mask(label, px(84), px(24), px(16), center=True), (cx - px(42), px(PAD + 81)))
    if more is not None and not ringing:          # חץ קטן בקצה: פותח וסוגר את ההרחבה
        x, y, r = ((PAD + MORE[0]) * k * z, (PAD + MORE[1]) * k * z, MORE[2] * k * z)
        color = tuple(c + (255 - c) // 4 for c in GRAY) if hover == "more" else GRAY
        lay(color, smooth(lambda d: d.ellipse((x - r, y - r, x + r, y + r), fill=255)))
        s = (1 if more else -1) * r * .22
        lay((255, 255, 255), smooth(lambda d: d.line([(x - r * .45, y - s), (x, y + s), (x + r * .45, y - s)], fill=255, width=round(r * .2), joint="curve")))
    left = SPOTS[tags[0]] + 40
    room, x0 = px(W - 46 - left), px(PAD + left)
    lay(AMBER, text_mask(state.lstrip("📞● "), room, px(26), px(18)), (x0, px(PAD + 18)))
    lay(TEXT, text_mask(name or number, room, px(38), px(27), True, shrink=(px(23), px(20), px(17))), (x0, px(PAD + 43)))
    if name:
        lay(SUB, text_mask(number, room, px(26), px(19)), (x0, px(PAD + 81)))
    return im


class CallPopup:
    """on_event מקבל "answer" / "hangup" / "mute" / "rec" / "dial" / "back" / "key5" וכו', מתוך thread אחר."""

    def __init__(self, on_event):
        self.on_event = on_event
        self.shown = False
        self.info = None            # מה שמוצג: state, name, number, ringing, muted, second
        self.x = self.y = 0
        self.hover = ""
        self.frames = []            # זמני המסגרות בתנועה האחרונה
        self.open = self.keypad = False     # ההרחבה, והמקלדת שבתוכה
        self.typed = self.rec = self.extra = ""
        self._panel = None          # התמונה של החלק הנפתח
        self._pill = None
        self._grow = None           # (מתי התחיל, נפתח?)
        self._move = None           # (התחלה, יעד, זמן התחלה, נכנס?)
        self._surface = None
        self.key = None             # מקש המענה: (תוספות, מקש). פעיל בכל המחשב, אבל רק בזמן צלצול
        self._armed = None
        self._before = None         # החלון שהמקלדת הייתה אצלו לפני שפתחו את לוח המקשים
        self._alive = True
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), daemon=True).start()
        ready.wait(5)

    # ── נקרא מהתוכנה הראשית ──
    def show(self, state, name, number, ringing, muted, rec="", second="", typed="", extra=""):
        self.rec, self.typed, self.extra = rec, typed, extra
        if not self.shown:
            self.open = self.keypad = False
        self.info = (state, name, number, ringing, muted, second)
        self.shown = True
        u32.PostMessageW(self.hwnd, WM_WAKE, 0, 0)

    def hide(self):
        if self.shown:
            self.shown = False
            u32.PostMessageW(self.hwnd, WM_WAKE, 0, 0)

    def close(self):
        u32.PostMessageW(self.hwnd, 0x10, 0, 0)

    def visible(self):
        return bool(u32.IsWindowVisible(self.hwnd))

    # ── ה-thread של החלונית ──
    def _run(self, ready):
        inst = k32.GetModuleHandleW(None)
        self._proc = PROC(self._wnd)
        u32.RegisterClassW(ctypes.byref(WNDCLASS(proc=self._proc, inst=inst, name=CLASS)))
        # שכבתי, מעל הכול, לא גונב את המקלדת ולא בשורת המשימות
        self.hwnd = u32.CreateWindowExW(0x80000 | 0x8 | 0x08000000 | 0x80, CLASS, "", 0x80000000,
                                        0, 0, 1, 1, None, None, inst, None)
        self.k = (u32.GetDpiForWindow(self.hwnd) or 96) / 96 * SCALE
        self._hand, self._arrow = u32.LoadCursorW(None, 32649), u32.LoadCursorW(None, 32512)
        dwm, m = ctypes.WinDLL("dwmapi"), w.MSG()
        ready.set()
        while self._alive:
            if self._move or self._grow:
                while u32.PeekMessageW(ctypes.byref(m), None, 0, 0, 1):
                    u32.DispatchMessageW(ctypes.byref(m))
                self._frame()
                if dwm.DwmFlush():          # מחכה לריענון הבא של המסך
                    time.sleep(.01)
            elif u32.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
                u32.DispatchMessageW(ctypes.byref(m))
            else:
                break
        u32.UnregisterClassW(CLASS, inst)

    # ── מקלדת ──
    def _arm(self):
        """תופס את מקש המענה כשמתחיל צלצול, ומשחרר אותו מיד כשהוא נגמר."""
        want = self.key if self.key and self.shown and self.info and (self.info[3] or self.info[5] == "answer") else None
        if want == self._armed:
            return
        if self._armed:
            u32.UnregisterHotKey(self.hwnd, 1)
        self._armed = want
        if want and not u32.RegisterHotKey(self.hwnd, 1, want[0] | hotkey.NOREPEAT, want[1]):
            self._armed = None
            log.warning("the answer key is taken by another program")

    def _keyboard(self, on):
        """כשלוח המקשים נפתח המקלדת עוברת לחלונית, וכשהוא נסגר היא חוזרת לתוכנה הקודמת."""
        now = u32.GetForegroundWindow()
        if on and now != self.hwnd:
            self._before = now
            u32.SetForegroundWindow(self.hwnd)
            u32.SetFocus(self.hwnd)
        elif not on:
            if now == self.hwnd and self._before and u32.IsWindow(self._before):
                u32.SetForegroundWindow(self._before)
            self._before = None

    @staticmethod
    def _down(vk):
        return u32.GetKeyState(vk) < 0

    def _pressed(self, vk):
        """מקש במקלדת של המחשב, כשהיא אצל החלונית -> שם הפעולה."""
        if self._down(18):
            return ""
        if self._down(17):
            return {86: "paste", 67: "copy"}.get(vk, "")
        if self._down(16):
            return {56: "key*", 51: "key#", 45: "paste"}.get(vk, "")
        if 48 <= vk <= 57 or 96 <= vk <= 105:
            return "key" + str((vk - 48) % 48)
        return {106: "key*", 8: "back" if self.typed else ""}.get(vk, "")

    def _wnd(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_WAKE:
                self._wake()
            elif msg == 0x312:              # מקש המענה
                self.on_event("answerkey")
            elif msg == 0x100 and self.shown and self.keypad:
                tag = self._pressed(wp)
                if wp == hotkey.ESC:
                    self._keyboard(False)
                elif tag:
                    self.on_event(tag)
            elif msg == 0x200:              # תנועת עכבר
                tag = self._hit(lp)
                if tag != self.hover:
                    self.hover = tag
                    self._paint()
                    u32.SetCursor(self._hand if tag else self._arrow)
                tme = (w.DWORD * 6)(24, 2)
                ctypes.cast(ctypes.byref(tme, 8), P(w.HWND))[0] = hwnd
                u32.TrackMouseEvent(tme)
            elif msg == 0x2A3:              # העכבר יצא
                self.hover = ""
                self._paint()
            elif msg == 0x202:
                tag = self._hit(lp)
                if tag in ("more", "pad") and self.shown:
                    self._toggle(tag)
                elif tag == "dial" and (not self.keypad or not self.typed):
                    if not self.keypad:         # קודם צריך להקיש מספר
                        self._toggle("pad")
                elif tag and self.shown:
                    self.on_event(tag)
                if self.keypad and self.shown and tag not in SPOTS:
                    self._keyboard(True)
            elif msg == 0x20 and self.hover:
                u32.SetCursor(self._hand)
                return 1
            elif msg == 0x21:
                return 3                    # לא להפעיל את החלון בלחיצה
            elif msg == 2:
                if self._armed:
                    u32.UnregisterHotKey(hwnd, 1)
                self._alive = False
                u32.PostQuitMessage(0)
            else:
                return u32.DefWindowProcW(hwnd, msg, wp, lp)
        except Exception:
            log.exception("popup")
        return 0

    def _hit(self, lp):
        if not self.info:
            return ""
        x, y = ctypes.c_short(lp & 0xFFFF).value / self.k - PAD, (ctypes.c_short(lp >> 16 & 0xFFFF).value - self._above()) / self.k - PAD
        if not self.info[3] and (x - MORE[0]) ** 2 + (y - MORE[1]) ** 2 <= 17 ** 2:
            return "more"
        if self.open and y < 0:
            y += GAP + TOOLS_H + (PAD_H if self.keypad else 0)
            for tag, (cx, cy, r) in panel_spots(self.keypad, self.extra, self.typed).items():
                if abs(x - cx) <= r + 6 and cy - r - 3 <= y <= cy + r + (3 if tag.startswith("key") or tag == "back" else 26):
                    return tag
            return ""
        for tag, cx in SPOTS.items():
            if (tag != "answer" or self.info[3] or self.info[5]) and abs(x - cx) <= 32 and 22 <= y <= 108:
                return tag
        if self.info[5] == "swap" and SPOTS["answer"] + 40 < x < W - 20 and 22 <= y <= 108:      # לחיצה על שם השיחה שבהמתנה
            return "answer"
        return ""

    def _above(self):
        """גובה החלק הנפתח שמעל החלונית, בפיקסלים."""
        return round((GAP + TOOLS_H + (PAD_H if self.keypad else 0)) * self.k) if self.open else 0

    def _toggle(self, tag):
        """פותח או סוגר בתנועה קצרה. החלונית עצמה נשארת במקומה."""
        base = self.y + self._above()
        if tag == "pad":
            self.keypad = not self.keypad
        else:
            self.open = not self.open
            self.keypad = False
        if not self.keypad:
            self._keyboard(False)
        self.hover = ""
        self.y = base - self._above()
        self._grow = time.perf_counter() if self.open else None
        self._paint()

    def _wake(self):
        self._arm()
        if not self.shown or self.info[3]:
            self._keyboard(False)
        area = w.RECT()
        u32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)
        width, height = round((W + 2 * PAD) * self.k), round((H + 2 * PAD) * self.k)
        away, home = area.left - width, area.left + round((14 - PAD) * self.k)
        entering = self._move[3] if self._move else self.visible()
        if self.shown:
            if not self.visible():
                self.x = away
            if self.info[3]:
                self.open = self.keypad = False
            self.y = area.bottom - height - round((14 - PAD) * self.k) - self._above()
            self._paint()
        if self.shown != entering:
            self.frames = []
            self._move = (self.x, home if self.shown else away, time.perf_counter(), self.shown)
            if self.shown:
                u32.SetWindowPos(self.hwnd, w.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)

    def _paint(self):
        if not self.info:
            return
        self._pill = draw(*self.info, hover=self.hover if self.hover in ("more", *SPOTS) else "", k=self.k, more=self.open)
        self._panel = draw_panel(self.keypad, self.typed, self.rec, "" if self.hover in ("more", *SPOTS) else self.hover, self.k, self.extra) if self.open else None
        self._compose()

    def _compose(self):
        im, up = self._pill, self._above()
        if up:
            p = min(1, (time.perf_counter() - self._grow) / GROW) if self._grow else 1
            if p >= 1:
                self._grow = None
            p = 1 - (1 - p) ** 3
            full = Image.new("RGBA", (im.width, im.height + up), (0, 0, 0, 0))
            panel, at = self._panel, (round(PAD * self.k), round(PAD * self.k) + round((1 - p) * 40 * self.k))
            if p < 1:
                panel = panel.copy()
                panel.putalpha(panel.getchannel("A").point(lambda v: round(v * p)))
            full.alpha_composite(panel, at)
            full.alpha_composite(im, (0, up))
            im = full
        if self._surface:
            self._surface.free()
        s = self._surface = Surface(*im.size)
        data = im.convert("RGBa").tobytes("raw", "BGRa")
        ctypes.memmove(s.bits, data, len(data))
        self._put()

    def _put(self):
        s = self._surface
        u32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(w.POINT(self.x, self.y)), ctypes.byref(w.SIZE(s.w, s.h)),
                                s.dc, ctypes.byref(w.POINT(0, 0)), 0, ctypes.byref(BLEND(0, 0, 255, 1)), 2)

    def _frame(self):
        if self._grow:
            self._compose()
        if not self._move:
            return
        start, goal, t0, enter = self._move
        now = time.perf_counter()
        self.frames.append(now)
        p = min(1, (now - t0) / SLIDE)
        ease = 1 - (1 - p) ** 4 if enter else p ** 3
        self.x = round(start + (goal - start) * ease)
        self._put()
        if p >= 1:
            self._move = None
            if not enter:
                u32.ShowWindow(self.hwnd, 0)
