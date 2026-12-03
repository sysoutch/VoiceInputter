"""Global hotkey matching for pynput key events.

Each action ("toggle", "send", ...) has a list of key names as recorded by the
hotkey dialog, e.g. ["F9"], ["CTRL", "F9"] or ["F8", "F8"].

- Names without repeats are a chord: fires once when the last key of the
  combination goes down while the others are held (left/right modifiers are
  treated alike). Held-key auto-repeat does not fire it again.
- Names with a repeated key are a tap sequence: fires when the keys are pressed
  in that order with at most TAP_TIMEOUT seconds between presses.
"""
import time

from pynput import keyboard

TAP_TIMEOUT = 0.5

_MODIFIER_ALIASES = {
    keyboard.Key.ctrl_r: keyboard.Key.ctrl_l,
    keyboard.Key.ctrl: keyboard.Key.ctrl_l,
    keyboard.Key.alt_r: keyboard.Key.alt_l,
    keyboard.Key.alt_gr: keyboard.Key.alt_l,
    keyboard.Key.alt: keyboard.Key.alt_l,
    keyboard.Key.shift_r: keyboard.Key.shift,
    keyboard.Key.shift_l: keyboard.Key.shift,
    keyboard.Key.cmd_r: keyboard.Key.cmd,
    keyboard.Key.cmd_l: keyboard.Key.cmd,
}


def normalize(key):
    """Comparable identity for a pynput key event."""
    if isinstance(key, keyboard.Key):
        return _MODIFIER_ALIASES.get(key, key)
    vk = getattr(key, "vk", None)
    if vk is not None:
        return ("vk", vk)
    char = getattr(key, "char", None)
    return ("ch", char.lower()) if char else key


def name_to_key(name):
    """Map a dialog key name ("CTRL", "F9", "A", "5", "SPACE") to normalize() form."""
    n = name.upper()
    special = {"CTRL": keyboard.Key.ctrl_l, "CONTROL": keyboard.Key.ctrl_l,
               "SHIFT": keyboard.Key.shift, "ALT": keyboard.Key.alt_l,
               "META": keyboard.Key.cmd, "WIN": keyboard.Key.cmd}
    if n in special:
        return special[n]
    if len(n) == 1 and n.isalnum():
        return ("vk", ord(n))  # Windows virtual-key codes for A-Z / 0-9
    if len(n) == 1:
        return ("ch", n.lower())
    key = getattr(keyboard.Key, n.lower(), None)
    return normalize(key) if key is not None else None


class HotkeyMatcher:
    def __init__(self, on_action, clock=time.time):
        self.on_action = on_action
        self.clock = clock
        self.bindings = {}  # action -> list of normalized keys
        self.held = set()
        self.taps = []
        self.last_tap = 0.0

    def set_binding(self, action, names):
        keys = [name_to_key(n) for n in (names or [])]
        keys = [k for k in keys if k is not None]
        if keys:
            self.bindings[action] = keys
        else:
            self.bindings.pop(action, None)
        return keys

    def press(self, key):
        k = normalize(key)
        if k in self.held:
            return  # auto-repeat of a held key
        self.held.add(k)

        now = self.clock()
        if now - self.last_tap > TAP_TIMEOUT:
            self.taps = []
        self.taps.append(k)
        self.last_tap = now

        # Longest bindings first, so CTRL+F9 wins over a plain F9 binding.
        for action, keys in sorted(self.bindings.items(), key=lambda b: -len(b[1])):
            if len(set(keys)) < len(keys):  # tap sequence such as F8+F8
                if self.taps[-len(keys):] == keys:
                    self.taps = []
                    self.on_action(action)
                    return
            elif k in keys and all(x in self.held for x in keys):
                self.on_action(action)
                return

    def release(self, key):
        self.held.discard(normalize(key))
