# Visual update: "bold / futuristic", red → orange

A new look for the dashboard (PC and phone) and for the app and tray icon. Nothing about
how Vision works changed: same pages, same buttons, same data.

## What you asked for

| Question | Choice |
|---|---|
| What to change | the dashboard and the app / tray icon (report figures stay as they are) |
| Style | bold / futuristic, made bolder after the first mock-up |
| Accent | red → orange (picked after comparing cyan, violet, acid green, red and yellow) |
| Icons | clean line icons instead of emoji |
| Density | compact, desktop first; the phone must stay easy to use |
| Phone navigation | five pages in the bottom bar, the rest under "More" |
| App icon | "iris": a segmented ring with a pupil |

A mock-up (one HTML page with an accent switcher) came first. The look was built only
after you approved it.

## Before and after

**PC (Today page)**

| Before | After |
|---|---|
| ![before](img/visuals-before-desktop.png) | ![after](img/visuals-after-desktop.png) |

**Phone, 375 px wide (Today page, and the new "More" menu)**

| Before | After | More |
|---|---|---|
| ![before](img/visuals-before-phone.jpg) | ![after](img/visuals-after-phone.jpg) | ![more](img/visuals-after-phone-more.jpg) |

Private details (the Tailscale address, the ntfy topic, the busiest programs) are blurred
in these screenshots.

## What changed, and why

![palette](img/visuals-palette.svg)

- **Colors.** Near-black background with a faint dot grid and a red haze at the top. One
  accent, a red → orange gradient that glows on what matters: the active page, primary
  buttons, badges, meters. Green, amber and pink-red still mean ok, warning and error.
- **Type.** Page titles fade from white to red; section labels are small monospace
  capitals with a glowing square; numbers, code and model names use a monospace font so
  columns line up.
- **Icons.** About 60 small line icons (`web/src/components/Icon.tsx`, one SVG path
  each, no new package) replace the emoji in the menu, buttons and the agents' step log.
  Emoji look different on Windows and Android and clashed with the new style.
- **Compact.** Smaller paddings and gaps on the PC, so more fits on screen.
- **Phone.** The bottom bar shows Today, Chat, Code, Library, News and **More**. More
  opens a panel with Memory, Learn, Approvals, Models and Connections, and its badge adds
  up theirs (pending approvals, for example). Before, ten pages scrolled sideways and some
  were off screen. Memory rows now put the text on its own line, and wide tables
  (Approvals, Models) scroll sideways instead of squeezing their words.
- **Logo and icons.** The ◉ became an "iris" (`web/src/components/Logo.tsx`). The same
  mark is drawn by Pillow for the tray icon and the phone app icons (`draw_iris` in
  `server/tray.py`), so all three match.

![icons](img/visuals-icons.png)

The tray icon still changes color with the voice assistant. Listening used to be red;
it is now **cyan**, because red is the normal color.

## Checks

- `npm run build`: type check and build clean.
- `ruff check .` and `ruff format`: clean. `pytest -q`: 155 passed.
- Every page looked at on the PC (1280 px) and on a 375 px phone screen, with live data.
  Fixed along the way: the big chat logo did not show on the phone (its gradient was
  defined in the hidden menu logo); memory rows and tables were cramped on the phone.

## Good to know

- The running Vision serves the new build at once (`web/dist`). The **tray icon** changes
  the next time the tray app starts.
- On the phone, the installed web app picks up the new icon when Android refreshes it,
  which can take a day; removing and adding it again to the home screen is immediate.
- To change the accent later, edit `--a1`, `--a2` and `--glow` at the top of
  `web/src/styles.css` and `ACCENT` in `server/tray.py`.
