# CSS, SCSS and Less (`css`)

SCSS and Less files and the CSS language server for [Untitled 3000](https://github.com/mstaniszczak/untitled3000),
as a language pack, with Prettier as a formatter. On editor 0.10.1 it also gives stylesheets an outline and go to definition
when there is no language server.

Based on [untitled3000#10](https://github.com/mstaniszczak/untitled3000/pull/10) by
[bstaniszczak](https://github.com/bstaniszczak).

Needs editor 0.10.0 or newer (the outline and go to definition without a server: 0.10.1). The
pack starts with the first CSS, SCSS or Less file you open, so a project with only `.css` files
has the outline and go to definition too.

## What you get

- **SCSS** (`.scss`) and **Less** (`.less`) as languages: colours (variables, nesting, `@mixin`
  / `@include`, pseudo-classes, `!important`, `//` comments), *Toggle Comment* with `//`, and
  `$gap-large` / `@brand-color` as one word (double-click, Ctrl+D). **CSS** (`.css`) is the
  editor's own language and stays so: disabling this pack leaves it as it was.
- **The CSS language server** for CSS, SCSS and Less: completion of properties, values and
  colours, problems, hover, go to definition and references of variables and mixins, rename,
  formatting (see
  [Code intelligence](https://github.com/mstaniszczak/untitled3000/blob/main/docs/user/language-servers.md)).

| Server | For | On by default | Install |
|---|---|---|---|
| `css` (`vscode-css-language-server`) | CSS, SCSS, Less | yes | `npm install -g vscode-langservers-extracted` |

  It runs on [Node.js](https://nodejs.org), which must be installed. Nothing is installed for you:
  until the server is found the status bar says so and the **Language Servers** tab shows the
  command. In a trusted folder a copy in the project's `node_modules/.bin` is used first. The
  server reads no project code, so it starts in any folder, trusted or not.
- **Prettier** as a formatter of CSS, SCSS and Less files (*Format: Format File*): `prettier --stdin-filepath <file>`,
  so Prettier picks the parser from the file name and reads the project's configuration
  (`.prettierrc`, `prettier.config.js`, `package.json`, `.editorconfig`, `.prettierignore`). The
  project's `node_modules/.bin/prettier` is used first, else `prettier` on `PATH`. It runs only in
  a **trusted** folder (Prettier configuration and plugins are code). It is **not run on save**
  unless you ask: `"format": {"formatters": {"prettier-css": {"on_save": true}}}` (a project without a
  Prettier configuration would be reformatted with Prettier's defaults on every save). Its name is
  `prettier-css` (the other pack's is `prettier-javascript`: a file has exactly one Prettier entry, whichever
  pack is installed). Nothing is installed for you. Based on
  [untitled3000-plugins#19](https://github.com/mstaniszczak/untitled3000-plugins/pull/19) by
  [bstaniszczak](https://github.com/bstaniszczak).
- **Without a server** (editor 0.10.1, plugin API 1.9):
  - the **Outline** pane, Goto Anything `@` and the "you are here" marker list the rules
    (nested ones below their parent), `@media` / `@supports` / `@container` / `@layer` groups,
    `@keyframes`, `@font-face`, SCSS `@mixin` and `@function` (with their parameters),
    `%placeholder` rules, Less mixins (`.name(@a) { }`) and the variables (`$name`, `@name`,
    `--name`) of the rule that declares them. When the server answers, its own symbols are used.
  - **Go to definition** (F12 or Ctrl+click when the editor setting `editor.ctrl_click` is `definition` (editor 0.10.2+)) from inside a stylesheet, asked only when the server
    and the other providers found nothing:

| Name under the caret | Opens |
|---|---|
| `$primary`, `vars.$primary` | `$primary:` — in the file, then in the files it `@use`s / `@forward`s / `@import`s, then in the project; `vars.` looks only in the module `vars` stands for |
| `@include button`, `mixins.button` | `@mixin button` (`-` and `_` in names are the same, as in Sass) |
| `double(2)`, `math.div(…)` | `@function double`; a built-in (`math.div`, `rgba`) has no definition and gives no answer |
| `@extend %card`, `@extend .btn` | the placeholder rule, the rule that defines the class (nesting followed: `.btn { &-primary {} }` defines `.btn-primary`) |
| `var(--space)` | every `--space:` of the file and the project's stylesheets |
| Less `@color`, `.bordered(4px);` | `@color:`, the mixin's rule |
| the file in `@use '…'`, `@forward`, `@import` (also `@import (reference) '…'`), `url(…)` | the file: partials `_x.scss`, `x/_index.scss`, `x.css`, `~package/x` and `package/x` in `node_modules` |

  Only files **inside the project folder** are read (links and junctions that lead elsewhere
  are not followed, an absolute or `../../..` import gives no answer), at most about 8 million
  characters are kept, they are freed after 60 idle seconds and when the editor no longer has
  the folder open, and a lookup stops at a deadline. A name that is defined nowhere gives no
  answer instead of a similar one. Going from a class in HTML, Twig or JSX to its rule belongs
  to the packs of those languages.

## Settings

Settings are `css.<key>` in `settings.jsonc` (or a project's `.untitled/project.json`).

| Key | Default | |
|---|---|---|
| `css.validate` | `true` | the server's problems for CSS, SCSS and Less |
| `css.provide_formatter` | `true` | the server formats (Shift+Alt+F); `false` = the server does not format; Prettier stays available under *Format: Format File* |
| `css.lint.unknown_properties` | `"warning"` | `"ignore"`, `"warning"` or `"error"` |
| `css.lint.unknown_at_rules` | `"warning"` | likewise |
| `css.lint.empty_rules` | `"warning"` | likewise |
| `css.lint.duplicate_properties` | `"ignore"` | likewise |
| `css.lint.vendor_prefix` | `"warning"` | a vendor prefixed property without the standard one |
| `css.lint.important` | `"ignore"` | `!important` |
| `css.lint.id_selector` | `"ignore"` | `#name` selectors |
| `css.lint.zero_units` | `"ignore"` | `0px` |
| `css.builtin_definitions` | `true` | go to definition without a server (editor 0.10.1); `false` switches it off |

The server is always sent its **complete** settings: for each of `css`, `scss` and `less` the
`validate`, `lint` (all 20 rules), `completion`, `hover` and `importAliases` sections, answered
to its `workspace/configuration` requests (the validation and lint options; completion and hover options also
reach the server through `didChangeConfiguration`, which editor 0.10.1 sends at start); and the
initialization options (`provideFormatter`, `handledSchemas`). Anything else goes into the
editor's own `lsp.servers.css`, which wins over the pack's settings:

```jsonc
"lsp": { "servers": { "css": {
  "settings": { "scss": { "lint": { "unknownAtRules": "ignore" } } },   // only SCSS files
  "initialization_options": { "dataPaths": ["custom-data.json"] }
} } }
```

A setting of the wrong type is ignored and a note says so in the **Language Servers** tab.

## Not there yet

- Indented Sass (`.sass`) is not a language of this pack and its files are not searched.
- `@use "pkg"` does not read a package's `package.json` (`sass` / `style` fields): give the file.
- Go to definition without a server is a text search, not Sass's own module system: `@use`
  `with (…)` configuration, `@forward … show / hide` and `@forward … as prefix-*` are not
  followed (a name behind a prefix gives no answer). A bare name sees the file, what it
  `@import`s or `@use`s `as *` and what those forward; a module used with a namespace is
  reached as `ns.$name` only. Variables follow Sass scope: parameters, `@each` / `@for` /
  `using ($x)` variables and local variables first, never an unrelated global of the same name.

## Tests

`tests/css/` (run with `uv run pytest` in the plugins repository): the manifest and file
detection, the start hook, the outline and the definitions (including hostile input: linear
cost, depth and result limits, imports that leave the project, junctions, cancelled lookups),
the program lookup of npm's `.cmd` shim, and — switched on by an environment variable — the
real server: set `CSS_SERVER_DIR` to the folder that has `vscode-css-language-server` (`npm
install --prefix <dir> vscode-langservers-extracted`, then `<dir>/node_modules/.bin`); without it
that test skips. `editor_tests/test_css_in_editor.py` colours real snippets in the real editor,
shows the outline and follows definitions (editor 0.10.1; see the Vim plugin's README, section
Tests, for how in-editor tests are run).

## License

[MIT](../LICENSE). Based on untitled3000#10 by bstaniszczak.
