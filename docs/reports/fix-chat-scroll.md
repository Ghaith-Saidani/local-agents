# Fix: long chats could not be scrolled

**Problem:** in a long conversation, the mouse wheel and the finger did nothing: the chat
stayed stuck on its first messages, and the message box was pushed off the screen. Same on
the PC and on the phone.

## Why

The chat page is a grid (conversation list | chat) inside `.main`, which hides anything
that overflows. The grid's only row was `auto`, so it grew to the height of **all** the
messages (2069 px in a 768 px window, 2462 px on the phone). The message list (`.messages`)
was therefore never shorter than its content, so it never got a scrollbar. The part that
overflowed was in `.main`, which hides overflow and cannot be scrolled by hand.

The old auto-scroll (`scrollIntoView` on an empty div at the end) also scrolled `.main`
itself, which is why the chat sometimes jumped half-way and then stayed stuck.

## What changed

1. **CSS** (`web/src/styles.css`): the chat grid row is `minmax(0, 1fr)` (never taller than
   the page) and `.messages` has `min-height: 0`, so the list keeps the space left between
   the header and the message box and scrolls inside it. `overscroll-behavior: contain`
   stops a fling at the end of the list from moving the page on the phone.
2. **Auto-scroll** (`web/src/pages/Chat.tsx`): it now scrolls only the message list, and
   only when you are already at the bottom (within 80 px). Reading older messages, a new
   step or answer no longer pulls you down. Opening a conversation or sending a message puts
   you at the bottom again.

Only the Chat page uses this layout (Screen conversations open there too). Study and the
other pages scroll as before.

## Checks

| | Before | After |
|---|---|---|
| PC (768 px high) | ![before](img/chat-scroll-before-desktop.jpg) | ![after](img/chat-scroll-after-desktop.jpg) |
| Phone (375 × 812) | ![before](img/chat-scroll-before-mobile.jpg) | ![after](img/chat-scroll-after-mobile.jpg) |

Measured in the built-in browser on a 20-message conversation:

- PC: `.messages` 653 px high with 1943 px of content; the wheel moves it (1289 → 789 px);
  the message box stays at the bottom of the window.
- Phone preset: `.messages` 623 px high with 2323 px of content, message box above the
  bottom bar; the wheel moves it (scrollbar visible). Real touch scrolling was not tested
  (the browser tool sends mouse events), but it uses the same scrolling list.
- With a fake streamed answer (the page's `fetch` replaced, nothing sent to Vision): at the
  bottom, the list follows the steps and the answer (gap stays at 1 px); scrolled up at
  300 px, it stays at 300 px while the answer arrives.
- `npm run build` (TypeScript check + Vite) passes. No Python changed.
