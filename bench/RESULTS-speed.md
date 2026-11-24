# exp/speed: putting the text on screen

After live decoding, the slowest step after release was typing: `xdotool type --delay 1`
needs about 0.8 s per 1,000 characters on an idle machine and 1.2-2.4 s on a busy one
(the receiving app must process every key event). A 60 s dictation is about 1,000 characters.

## Measured (Xvfb + a Qt text box; `workspace/tests/phonon_typing/run.py`)

Time until the whole text is visible in the box, 3,000 characters, laptop under load:

| method | on screen | per 1k chars | text intact |
|---|---|---|---|
| `xdotool type --delay 1` (previous) | 3.7-7.2 s | 1.2-2.4 s | yes (ASCII) |
| `xdotool type --delay 0` | 5.4-5.9 s | 1.8-2.0 s | yes, but the app is the bottleneck |
| clipboard paste (`insert.py`) | **0.03-0.09 s** | 0.01-0.03 s | yes, unicode too |

`--delay 0` barely helps: xdotool finishes sooner but the app still processes one key event
per character. Paste is one key event for any length.

`xdotool type` also loses characters that have no key in the current keymap (an em dash was
dropped in Xvfb); paste carries any unicode.

## insert.py behaviour (checked in Xvfb and by tests/test_insert.py)

| clipboard before | window | result |
|---|---|---|
| text | any app | paste with Ctrl+V; the old text is put back 1 s later |
| text | gnome-terminal and other terminals | paste with Ctrl+Shift+V |
| empty | any | paste; nothing to restore |
| image / files | any | **typed**; the clipboard is not touched |
| any | xterm / urxvt / st | typed |
| changed by the user within 1 s | - | not restored (their new copy wins) |
| xclip error | - | typed |

The transcript is saved before it is inserted, so Ctrl+Alt+V can always insert it again.

`--insert type` (or `PHONON_INSERT=type`) restores the old behaviour.
