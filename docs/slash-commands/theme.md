# /theme

*Switch the colour theme, or toggle an accessibility modifier.*

| | |
| --- | --- |
| **Usage** | `/theme [theme-id\|colorblind\|motion] [on\|off]` |
| **Aliases** | `/appearance` |
| **Category** | [Settings](overview.md#settings) |

## What it does

Changes the colors. With nothing after it, the command opens a list where you can try each theme. The choice is saved and applies at once.

Themes: `velune` (default), `amber`, `emerald`, `crimson`, `azure`, `graphite`, `abyss`, `verdigris`, `orchid`, `solstice`, `glacier`, `ember`, `mulberry`, `lichen` and `nocturne`.

## Options

| Type | Result |
| --- | --- |
| `/theme` | Open the list |
| `/theme <name>` | Apply a theme |
| `/theme colorblind on\|off` | Use colors that are easier to tell apart |
| `/theme motion on\|off` | Turn animations on or off |

## Examples

```text
/theme emerald         # apply one
/theme colorblind on   # safer colors
/theme motion off      # no animations
```

## Good to know

- The color-blind and motion settings stay when you change theme.

## Related

[/vim](vim.md) · [/config](config.md)
