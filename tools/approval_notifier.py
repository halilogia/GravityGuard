"""GravityGuard desktop approval popup: pure Tkinter window with one-click Allow / Deny buttons.

No Windows Toast, no external venv, zero dependencies beyond Python stdlib (tkinter + winsound).
"""
import os
import re
import sys
import tkinter as tk
from pathlib import Path

if sys.platform == "win32":
    import winsound

ENGINE = Path(__file__).resolve().parent.parent / "engine"
sys.path.insert(0, str(ENGINE))

import approval_control as control
from gravityguard_engine import approvals as apr

POLL_MS = 1500
CHOICE = re.compile(r"^(allow|deny):([0-9a-f]{16})$")

# Obsidian Dark Minimalist Theme
BG_WINDOW = "#111827"
BG_CARD = "#1f2937"
BG_CODE = "#0f172a"
BORDER_CODE = "#334155"
TEXT_HEADER = "#f8fafc"
TEXT_BODY = "#cbd5e1"
TEXT_MUTED = "#94a3b8"
TEXT_AMBER = "#f59e0b"
TEXT_CYAN = "#38bdf8"
BTN_ALLOW = "#10b981"
BTN_ALLOW_HOVER = "#059669"
BTN_DENY = "#ef4444"
BTN_DENY_HOVER = "#dc2626"
BTN_DISMISS = "#374151"


def answer(arguments: str) -> str:
    """Apply a button press. Returns a short result for the log line."""
    match = CHOICE.match(arguments or "")
    if not match:
        return "ignored"
    action, ticket_id = match.groups()
    try:
        control.handle({"action": action, "id": ticket_id})
    except apr.ApprovalError as exc:
        return f"not applied: {exc}"
    return action


def _clean_reason(raw: str, rule: str) -> str:
    """Strip noisy rule prefixes, leading stop symbols, and trailing ticket footer hints."""
    text = str(raw or "").strip()
    text = re.sub(r"^[\U0001f6d1\u26a0\ufe0f\s]+", "", text)
    if rule:
        text = re.sub(rf"^\[{re.escape(rule)}\]\s*:?\s*", "", text)
    text = re.sub(r"^\[[A-Z0-9_]+\]\s*:?\s*", "", text)
    text = text.split("\n\nBu eylemi bir kez")[0].split("\nOnay:")[0].split(" (Onay bileti:")[0].strip()
    return text[:260]


class ApprovalWindow:
    def __init__(self, root: tk.Tk, ticket: dict, on_close, slot: int = 0) -> None:
        self.id = str(ticket.get("id") or "")
        self.on_close = on_close
        action = ticket.get("action") or {}
        rule = str(ticket.get("rule") or "KURAL")
        tool = str(action.get("tool") or "tool")
        what = str(action.get("command") or action.get("target") or "?")[:300]
        reason = _clean_reason(ticket.get("reason", ""), rule)

        self.win = tk.Toplevel(root)
        self.win.title("GravityGuard Onay Bekliyor")
        self.win.attributes("-topmost", True)
        self.win.configure(bg=BG_WINDOW, padx=14, pady=12)
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        # Header: Rule + Tool
        hdr = tk.Frame(self.win, bg=BG_WINDOW)
        hdr.pack(fill="x", pady=(0, 8))
        tk.Label(hdr, text=f"◆ {rule}", fg=TEXT_AMBER, bg=BG_WINDOW, font=("Segoe UI", 11, "bold")).pack(side="left")
        tk.Label(hdr, text=tool, fg=TEXT_CYAN, bg=BG_CARD, font=("Consolas", 9, "bold"), padx=6, pady=2).pack(side="right")

        # Command / Target code box
        code_box = tk.Frame(self.win, bg=BG_CODE, highlightbackground=BORDER_CODE, highlightthickness=1, padx=8, pady=6)
        code_box.pack(fill="x", pady=(0, 8))
        tk.Label(code_box, text="KOMUT / HEDEF", fg=TEXT_MUTED, bg=BG_CODE, font=("Segoe UI", 7, "bold"), anchor="w").pack(fill="x")
        tk.Label(code_box, text=what, fg=TEXT_HEADER, bg=BG_CODE, font=("Consolas", 9), wraplength=420, justify="left", anchor="w").pack(fill="x", pady=(2, 0))

        # Reason text
        if reason:
            tk.Label(self.win, text=reason, fg=TEXT_BODY, bg=BG_WINDOW, font=("Segoe UI", 9), wraplength=430, justify="left", anchor="w").pack(fill="x", pady=(0, 10))

        # Action Buttons
        bar = tk.Frame(self.win, bg=BG_WINDOW)
        bar.pack(fill="x")

        self.allow_btn = tk.Button(
            bar, text="✓ İzin Ver (30 dk)", bg=BTN_ALLOW, fg="#042f2e", activebackground=BTN_ALLOW_HOVER,
            font=("Segoe UI", 9, "bold"), relief="flat", padx=12, pady=6, cursor="hand2",
            command=lambda: self.decide("allow")
        )
        self.allow_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.deny_btn = tk.Button(
            bar, text="✕ Reddet", bg=BTN_DENY, fg="#ffffff", activebackground=BTN_DENY_HOVER,
            font=("Segoe UI", 9, "bold"), relief="flat", padx=12, pady=6, cursor="hand2",
            command=lambda: self.decide("deny")
        )
        self.deny_btn.pack(side="left", padx=(0, 6))

        self.dismiss_btn = tk.Button(
            bar, text="Sonra", bg=BTN_DISMISS, fg=TEXT_MUTED,
            font=("Segoe UI", 9), relief="flat", padx=10, pady=6, cursor="hand2",
            command=self.close
        )
        self.dismiss_btn.pack(side="right")

        self.win.bind("<Escape>", lambda _e: self.close())
        self.win.update_idletasks()

        # Position at bottom-right
        w = max(440, self.win.winfo_reqwidth())
        h = self.win.winfo_reqheight()
        x = self.win.winfo_screenwidth() - w - 24
        y = self.win.winfo_screenheight() - h - 72 - slot * (h + 8)
        self.win.geometry(f"{w}x{h}+{x}+{max(24, y)}")

    def decide(self, action: str) -> None:
        answer(f"{action}:{self.id}")
        self.close()

    def close(self) -> None:
        if self.win.winfo_exists():
            self.win.destroy()
        self.on_close(self.id)


def run() -> None:
    root = tk.Tk()
    root.withdraw()
    shown: dict[str, ApprovalWindow | None] = {}

    def forget(ticket_id: str) -> None:
        shown[ticket_id] = None

    def poll() -> None:
        pending = {t["id"]: t for t in apr.list_pending()}
        active_slots = [p for p in shown.values() if p is not None]
        for ticket_id, ticket in pending.items():
            if ticket_id not in shown or shown[ticket_id] is None:
                shown[ticket_id] = ApprovalWindow(root, ticket, forget, slot=len(active_slots) % 4)
                if sys.platform == "win32":
                    try:
                        winsound.MessageBeep(winsound.MB_ICONASTERISK)
                    except OSError as exc:
                        print(f"sound notification skipped: {exc}", file=sys.stderr)
        for ticket_id, popup in list(shown.items()):
            if popup and ticket_id not in pending:
                popup.close()
        root.after(POLL_MS, poll)

    poll()
    root.mainloop()


def preview() -> None:
    """Render the popup with a sample ticket and save a screenshot (no real ticket is created)."""
    out = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else Path(__file__).resolve().parent.parent / "screenshots" / "approval_popup_preview.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    root = tk.Tk()
    root.withdraw()
    sample = {
        "id": "0123456789abcdef",
        "rule": "ARCH_RATCHET_GROWTH_DENY",
        "reason": "Dosya 500 satır tavanını aştığı için engellendi; yeni sorumluluğu alt modüle ayırın.",
        "action": {"tool": "edit_file", "target": "engine/gravityguard_engine/dispatcher.py"},
    }
    popup = ApprovalWindow(root, sample, lambda _id: None, slot=0)
    popup.win.update()

    def capture() -> None:
        from PIL import ImageGrab
        x, y = popup.win.winfo_rootx(), popup.win.winfo_rooty()
        w, h = popup.win.winfo_width(), popup.win.winfo_height()
        ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(str(out))
        root.destroy()

    root.after(400, capture)
    root.mainloop()
    print(f"Preview saved: {out}")


if __name__ == "__main__":
    flag = sys.argv[1] if len(sys.argv) > 1 else ""
    {"--preview": preview}.get(flag, run)()
