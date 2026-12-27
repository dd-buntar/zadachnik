# KaTeX 0.19.4 — локальный браузерный дистрибутив

Версия: **0.19.4**.

Источник и проверка целостности перед копированием:

- npm-реестр: `https://registry.npmjs.org/katex/0.19.4`, архив
  `https://registry.npmjs.org/katex/-/katex-0.19.4.tgz`;
  SHA-512 `sha512-A6BFAST8DIJsneMOcyX59AYfUi7CMul1Mr37YVBLGtXNaSvhY0LBLZPffzlrLtWz2eAtV2DYrR6RkK1rvq2aXw==`,
  SHA-1 `6e0b2a9c4bc086eeefcc07fb73a00dc3f0a34ddb`.
- GitHub Releases: `https://github.com/KaTeX/KaTeX/releases/tag/v0.19.4`,
  архив `katex.zip` SHA-256
  `8652f6b158aa685ac075e0012d1a78033cf664c780e25e3c6eca353f9c7f16b1`.

Файлы `katex.min.js`, `katex.min.css` и все 60 файлов `fonts/` из `dist/`
совпадают по SHA-256 с архивом GitHub Releases. Скрипт `contrib/auto-render`
намеренно не включён: компонент рендерит только собственные блоки формул.

Лицензии:

- KaTeX — MIT, текст в `LICENSE` (Copyright (c) 2013-2020 Khan Academy and
  other contributors).
- Шрифты KaTeX — SIL Open Font License 1.1 (заявлено в таблице `name`
  каждого TTF-файла, идентификаторы имени 13 и 14); текст в
  `LICENSE-fonts.txt`.

Контрольные SHA-256 скопированных файлов:

- `katex.min.js` — `62413c6678a2796f27d776f60e3d596d2421b6b511b26ae533415a1f39ef8a35`
- `katex.min.css` — `c6d73fb51fca31eca707ef17901433dadc2c13eb43197b1b38d484552b3c0dcd`
- `LICENSE` — `766ccc1f306c885aa45542a9846bbd0a505b27a0374f146778171c2254ce18e3`
- `fonts/KaTeX_Main-Regular.woff2` — `c2342cd8b869e01752a9321dc17213fc40d4d04c79688c1d43f2cf316abd7866`
