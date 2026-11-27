# Brand assets

The console is styled to the Bosch web application language, but the official
assets are not bundled with this repository. Add them here and they are picked
up on the next build (`npm run build`), with no code change:

| File | Used for | Without it |
|---|---|---|
| `supergraphic.svg` | The stripe across the top of every page | A placeholder gradient in the Bosch palette |
| `logo.svg` | The logo at the left of the header | Only the product name is shown |

Bosch Sans is also not bundled. Install the font on the machine, or add
`@font-face` rules to `src/theme/bosch.css`, and it is used automatically; until
then the console falls back to Arial.

Get the assets from the Bosch brand portal. Every colour, radius and font in
the console is set in `src/theme/bosch.ts` and `src/theme/bosch.css`.
