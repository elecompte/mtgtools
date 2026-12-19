# Beleren typography

Beleren is the custom Wizards of the Coast typeface designed by Delve Fonts.
No font binary is included: the designer does not offer a public embedding license.
Place your licensed webfont at `static/fonts/Beleren.woff2` when you have permission
to redistribute and embed it, then add `url("/static/fonts/Beleren.woff2") format("woff2")` to the `src` list in `static/css/fonts.css`. The app also recognizes a locally installed Beleren
or Beleren Bold font. Until then, all screens use the bundled CSS serif fallback.
No browser requests go to an external font service.
