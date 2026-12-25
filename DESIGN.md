---
version: alpha
name: LabManager Clinical Precision
description: Dual-scheme scientific dashboard design system (Clinical Porcelain Light and Calibrated Slate-Ink Dark Console) for intranet university laboratory operations.
---

# LabManager Clinical Precision Design System

LabManager is an intranet-first research operations platform used daily by faculty PIs, lab managers, finance administrators, and graduate students. The interface takes its cues from porcelain laboratory benches, anodized aluminum instrumentation, and optical cobalt indicators: calm, crisp, flat-bordered, and free of decorative chrome.

## Colors

The palette pairs high-contrast architectural neutrals with a single optical cobalt accent (`primary`). Semantic status colors (`success`, `warning`, `danger`, `info`) are reserved for real operational state, always paired with explicit Chinese text labels or iconography (never color alone). Both light and dark color schemes meet WCAG AA (`>= 4.5:1` for text, `>= 3:1` for non-text UI boundaries).

```yaml
colors:
  light:
    canvas: "#F4F6F9"
    surface: "#FFFFFF"
    subtle: "#EDF1F6"
    rail: "#FAFBFD"
    borderSubtle: "#E2E8F0"
    borderStrong: "#CBD5E1"
    borderControl: "#94A3B8"
    textPrimary: "#0F172A"
    textSecondary: "#334155"
    textMuted: "#526071"
    primary: "#0B57D0"
    primaryHover: "#0842A0"
    primaryTint: "#EBF2FE"
    success: "#0F766E"
    warning: "#B45309"
    danger: "#B91C1C"
    info: "#0369A1"
  dark:
    canvas: "#0C1118"
    surface: "#121923"
    subtle: "#192230"
    rail: "#0F151F"
    borderSubtle: "#243041"
    borderStrong: "#33445C"
    borderControl: "#526782"
    textPrimary: "#F1F5F9"
    textSecondary: "#CBD5E1"
    textMuted: "#94A3B8"
    primary: "#5B9BFF"
    primaryHover: "#7BB0FF"
    primaryTint: "#142642"
    success: "#2DD4BF"
    warning: "#FBBF24"
    danger: "#F87171"
    info: "#38BDF8"
```

## Typography

Intranet deployments cannot rely on external CDNs. Typography uses an offline architectural sans-serif stack with `font-variant-numeric: tabular-nums` for financial balances, execution percentages, quantities, and dates. A system monospace stack is used strictly for machine fingerprints, CAS registry numbers, batch codes, and task identifiers. All font sizes use `rem` with unitless `line-height` and a minimum `0.8125rem` (`13px`) floor above the fold.

```yaml
typography:
  kpi:
    fontFamily: "Inter, IBM Plex Sans, PingFang SC, Hiragino Sans GB, Microsoft YaHei, system-ui, sans-serif"
    fontSize: 1.75rem
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: -0.025em
  title:
    fontFamily: "Inter, IBM Plex Sans, PingFang SC, Hiragino Sans GB, Microsoft YaHei, system-ui, sans-serif"
    fontSize: 1.125rem
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: -0.015em
  heading:
    fontFamily: "Inter, IBM Plex Sans, PingFang SC, Hiragino Sans GB, Microsoft YaHei, system-ui, sans-serif"
    fontSize: 0.9375rem
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: -0.005em
  body:
    fontFamily: "Inter, IBM Plex Sans, PingFang SC, Hiragino Sans GB, Microsoft YaHei, system-ui, sans-serif"
    fontSize: 0.875rem
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: 0
  sm:
    fontFamily: "Inter, IBM Plex Sans, PingFang SC, Hiragino Sans GB, Microsoft YaHei, system-ui, sans-serif"
    fontSize: 0.8125rem
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: 0
```

## Rounded & Spacing

Panels use flat `1px` borders instead of drop shadows, avoiding nested card-in-card cages. Controls stay crisp and compact for high-density laboratory tables.

```yaml
rounded:
  control: 6px
  panel: 8px
  dialog: 10px
```

```yaml
spacing:
  pageGap: 16px
  panelPaddingY: 16px
  panelPaddingX: 20px
  sidebarWidth: 244px
  sidebarCollapsed: 68px
  topbarHeight: 56px
```

## Layout Shell & Dual-Scheme Behavior

- **Direct-to-data opening**: The dashboard opens straight into live approvals, budget execution alerts, low-stock warnings, and recent project progress with zero marketing hero banner.
- **Responsive rail navigation**: Desktop shows a collapsible left rail (`244px` / `68px`) grouped by research workflow (`总览`, `科研执行`, `经费与资源`, `团队与治理`, `授权与实例`). Below `960px`, navigation transitions into a slide-over drawer.
- **Single-line header**: A `56px` header holds the menu/collapse toggle, semantic `<h1>` route title, group switcher (`X-Group-Id`), unread notification shortcut, light/dark console toggle, and user menu.
- **Native dual-scheme switching**: `<meta name="color-scheme" content="light dark">` plus an inline FOUC-prevention script drives CSS `color-scheme` and `light-dark()` tokens across both custom surfaces and Element Plus component variables. The two-state header toggle switches between the rendered scheme's opposite and the OS default (`localStorage` key `lm-color-scheme`).

## Accessibility Commitments

- Semantic landmarks (`<aside>`, `<header>`, `<nav aria-label="...">`, `<main id="lm-main-content">`) and a focusable skip link.
- Visible `:focus-visible` indicator (`2px solid` optical cobalt outline with `2px` offset).
- Explicit CSS transition properties (`160ms cubic-bezier(0.22, 1, 0.36, 1)`); honors `prefers-reduced-motion: reduce`.
- `@media (forced-colors: active)` fallback rules so high-contrast modes keep visible borders and focus rings.
- Styled `scrollbar-color` / `scrollbar-width: thin` with `@supports not (scrollbar-color: auto)` WebKit fallback.
