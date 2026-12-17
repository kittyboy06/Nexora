# Design System: NEXORA — Neo-Brutalist Scrapbook UI

## 1. Visual Theme & Atmosphere
NEXORA is a local autonomous AI desktop workspace built with **Neo-Brutalism structure** and a restrained **Scrapbook / Collage personality**. The atmosphere resembles a creative studio notebook paired with precision engineering control: flat solid surfaces, crisp 2px high-contrast borders, hard offset drop shadows without blur, moderately rounded corners, and zero gradients or generic AI glow effects.

## 2. Color Palette & Roles

### Primary Palette
- **Paper Cream** (#F5EEDC) — Light theme primary canvas background and dark theme border/primary ink
- **Ink Black** (#171717) — Light theme primary text, 2px structural borders, hard offset shadows, and logo outlines
- **Sticker Yellow** (#FFCE32) — Active navigation highlights, selected states, approval-waiting tags, and emphasis stickers
- **Electric Blue** (#4D75F5) — Primary actions (Send button, active execution), links, and interactive controls
- **Paper Coral** (#FF7866) — Warnings, failed states, sensitive permissions, and secondary callouts
- **Mint Green** (#9BCB9A) — Completed states, safe permissions, healthy status indicators

### Supporting Scrapbook Accents (Use Sparingly)
- **Lavender** (#D8C8F0) — Secondary category cards
- **Faded Peach** (#E8B7A1) — Decorative annotation accents
- **Dusty Mint** (#B8D9D2) — Secondary surface chips
- **Vintage Paper** (#E6DDA8) — Note/index label backgrounds
- **Muted Blue Grey** (#C7C9D8) — Cancelled states and subtle info panels

### Theme Tokens
- **Light Theme:** Canvas `#F5EEDC`, Primary Surface `#FFFFFF`, Secondary Surface `#EFE7D5`, Primary Text `#171717`, Secondary Text `#625F58`, Borders `#171717` (2px solid), Hard Shadow `4px 4px 0px #171717`.
- **Dark Theme:** Canvas `#191919`, Primary Surface `#262626`, Secondary Surface `#303030`, Primary Text `#F5EEDC`, Secondary Text `#B8B2A7`, Borders `#F5EEDC` (2px solid), Hard Shadow `4px 4px 0px #000000`.

## 3. Typography Rules
- **Headings:** `Space Grotesk` (weights 700–800) for page titles, section headings, branding, and key labels.
- **Interface Text:** `Inter` (weights 400–600) for chat messages, descriptions, navigation tooltips, inputs, and buttons.
- **Technical Metadata:** `JetBrains Mono` (weights 400–600) for model identifiers, tool names, execution logs, task IDs, timestamps, and system status badges.

## 4. Component Stylings
- **Borders & Geometry:** 2px solid borders on standard controls and cards (`3px` on key focal containers). Corners: `8px` small controls, `12px` standard cards, `16px` large panels. No pill-shaped blobs except compact status tags.
- **Hard Offset Shadows:** Zero blur. Default card `4px 4px 0px`, elevated card `6px 6px 0px`, small button `3px 3px 0px`.
- **Buttons:** Flat solid fill (`#4D75F5` primary with Ink Black outline, `#FFFFFF`/`#262626` secondary). Tactile hover lift and active press down.
- **Scrapbook Details:** Selective paper index tabs, small rectangular sticker badges, subtle taped-note headers, and restrained editorial annotations. Never clutter functional views.

## 5. Layout Principles
- **Landing Screen:** Main Chat workspace with a slim left vertical icon rail (`Chat History toggle`, `Chat`, `Tasks`, `Tools`, `Skills`, `Models`, and `Settings` at bottom). No horizontal top navigation tabs.
- **Collapsible Chat History:** Notebook-index drawer toggled from top-left, collapsible to preserve centered reading space.
- **Chat Column:** Centered comfortable reading width (~760px), distinct user vs. assistant sections, clean formatted headings/lists/code blocks, prominent multiline composer at bottom.

## 6. Anti-Patterns (Banned)
- No gradients, glassmorphism, or blurred drop shadows.
- No decorative emojis or random placeholder/mock data.
- No generic AI brain/robot/neural-network visuals.
- No horizontal navigation tab bars.
