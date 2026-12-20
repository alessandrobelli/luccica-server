# Themes in Lùccica

A theme sets the colours of the reader and how the spoken word is marked.

## Using themes

In the reader (**Aa → Theme**) or in **Settings → Look**:

- **Pick a theme**: tap its preview.
- **Light or dark**: under **Appearance**, **Auto** follows the phone; **Light** and **Dark** keep one.
- **Add a theme**: tap **Import theme file** and choose a `.json` or `.rtheme` file.
- **Remove a theme you added**: press and hold its preview, or select it and tap
  **Remove the theme**. Built-in themes cannot be removed.

## Writing a theme

```json
{
  "format": "luccica-theme",
  "name": "Lavender Night",
  "light": { "page": "#F3F0F7", "text": "#2B2735", "accent": "#6B4FA0", "highlight": "#6B4FA02E" },
  "dark":  { "page": "#23202B", "text": "#ECE6F4", "accent": "#B79CEB", "highlight": "#B79CEB40" },
  "highlight": { "style": "underline" }
}
```

Start from [`themes/lavender-night.json`](themes/lavender-night.json), which has every colour.

| Field | Meaning |
|---|---|
| `name` | Required. Shown under the preview. Importing a theme with the same name replaces the earlier one. |
| `light`, `dark` | At least one; if one is missing, the other is used for both. |
| `highlight.style` | How the spoken word is marked: `fill` (the default), `underline`, `outline`, or `text` (the word changes colour). |
| `highlight.radius` | How round the corners of `fill` and `outline` are. The default is nearly square. |
| `format` | `"luccica-theme"`. A file with `"raccontami-theme"`, its name before, is still accepted on import. Apps up to 0.4.1 accept only that old one. Any other value is refused. |
| `author` | Optional, free text. |

### Colours

`#RRGGBB`, or `#RRGGBBAA` to make them see-through, as in CSS. A missing colour is taken from the built-in
theme Alessandrite.

| Colour | Used for |
|---|---|
| `page` | The background of the text. |
| `text` | The text of the book. |
| `accent` | The play button, progress, selected items, and the `underline` and `outline` highlight. |
| `highlight` | The background of the spoken word with the `fill` style. |
| `surface` | Panels and sheets. |
| `raised` | Buttons, chips, the part of the progress bar not yet played. |
| `line` | Thin borders. |
| `textMuted` | Secondary text. |
| `textFaint` | The least important labels. |
| `untimedText` | Text that is never read aloud (front matter, captions). |
| `danger` | Errors and delete buttons. |

## Tips

- The first four colours do most of the work: start with `page`, `text`, `accent` and `highlight`.
- Keep `highlight` see-through (last two digits between `2E` and `47`), so the word stays readable under it.
- Look at the theme in both light and dark: **Aa → Appearance**.
