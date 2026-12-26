import os, sys, time
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(H, "..", "app"))
import main, ctypes
from PIL import Image
main.CONTACTS_PATH = os.path.join(H, "c_shot.json"); main.SETTINGS_PATH = os.path.join(H, "s_shot.json")
main.ringer.winsound.PlaySound = lambda *a: None; main.install.autostart = lambda on=None: False; main.BTPhoneApp._first_setup = lambda s: None
app = main.BTPhoneApp(); app._phone.close(); app._phone.win.exe = [sys.executable, os.path.join(H, "fake_bridge.py")]
def run(s):
    e = time.time() + s
    while time.time() < e: app.update(); time.sleep(.02)
run(.5); app._scan(); run(1); app._connect(app._devices[0]); run(4)
app._book.add(app._phone.mac, "ישראל ישראלי מהמשרד הראשי בירושלים", "03-1234567"); app._phone.win.send("ring"); run(1)
from ctypes import wintypes as w
u, g = ctypes.windll.user32, ctypes.windll.gdi32
for f in (u.GetDC, u.GetAncestor, g.CreateCompatibleDC, g.CreateCompatibleBitmap, g.SelectObject): f.restype = ctypes.c_void_p
def shot(win, name):
    h = ctypes.c_void_p(u.GetAncestor(ctypes.c_void_p(win.winfo_id()), 2)); r = w.RECT(); u.GetWindowRect(h, ctypes.byref(r)); W, HH = r.right - r.left, r.bottom - r.top
    dc = ctypes.c_void_p(u.GetDC(None)); m = ctypes.c_void_p(g.CreateCompatibleDC(dc)); b = ctypes.c_void_p(g.CreateCompatibleBitmap(dc, W, HH)); g.SelectObject(m, b)
    u.PrintWindow(h, m, 2)
    hdr = (ctypes.c_uint32 * 10)(40, W, (-HH) & 0xffffffff, 1 | 32 << 16, 0, 0, 0, 0, 0, 0); buf = ctypes.create_string_buffer(W * HH * 4)
    g.GetDIBits(m, b, 0, HH, buf, hdr, 0); Image.frombuffer("RGB", (W, HH), buf, "raw", "BGRX", 0, 1).save(os.path.join(H, name))
for i, (n, k, t, x) in enumerate((("סבא", "RECEIVED", "20261223T111500", 95), ("אבא", "DIALED", "20261222T091500", 1284), ("ישראל ישראלי מהמשרד הראשי", "MISSED", "20261201T101500", 0))): app._book.add(app._phone.mac, n, f"03-555000{i}"); app._book.add_call(app._phone.mac, f"03-555000{i}", k, t, x)
for i in range(7): app._book.add_call(app._phone.mac, "03-5550001", ("DIALED", "RECEIVED", "MISSED")[i % 3], f"20261222T1{i}1500", 40 * i)
app._refresh_calls(); run(.3); app._calls_view.canvas.event_generate("<Button-1>", x=60, y=25); run(.2); shot(app, "main.png")
app._open_options(); run(.8); shot(app._options_win, "options.png"); app.on_close(); [os.remove(p) for p in (main.CONTACTS_PATH, main.SETTINGS_PATH) if os.path.exists(p)]

for name, make in (("install.png", main.installer_window), ("uninstall.png", main.uninstaller_window)):
    app = make(); run(.6); shot(app, name); app.destroy()
