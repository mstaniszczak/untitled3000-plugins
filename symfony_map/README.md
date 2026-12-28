# Symfony Map (`symfony_map`)

A map of a **Symfony** project inside [Untitled 3000](https://github.com/mstaniszczak/untitled3000),
for what is Symfony's own: go to definition (F12 or Ctrl+click when the editor setting `editor.ctrl_click` is `definition` (editor 0.10.2+)) for route names, bundle templates,
the project's Twig functions and filters, translation keys and Stimulus controllers; hover and
completion for route and template names; a pane with every route; the uses of a template; the
project's console commands; a diagram of its Doctrine entities; the services of the container,
what autowiring injects and the environment variables of the `.env` files. Based on
untitled3000-plugins#19 by bstaniszczak.

Needs **Untitled 3000 0.10.1** (plugin API 1.9: the editor's own file list and fallback
definition providers). It works next to the `php` pack and its language servers: this plugin
never repeats what they answer (see below).

## Install

**Plugins: Install from URL...** with

```
https://github.com/mstaniszczak/untitled3000-plugins#symfony_map
```

The plugin installs nothing and has no settings you must touch. It is active in a project
that has a `bin/console`, a `symfony.lock` or `symfony/framework-bundle` in its
`composer.json`; other PHP projects are left alone.

## One source for each answer

* **Route names** (`path('blog_show')`), **service ids, parameters and environment variables**:
  nobody else knows them, so this plugin answers.
* **Everything else in go to definition** (templates, Twig functions and filters, message
  keys, Stimulus) is a *fallback* provider: it is asked only when the language server and the
  other providers (the `php` pack's own search) found nothing, so there is never a second
  list next to a server's exact answer. Classes, members, variables, blocks and macros are
  theirs.
* The project's files are the editor's own list (the one behind Goto Anything, `.gitignore`
  respected); the plugin never walks the disk. Files over 1 MB, and files outside the project
  folder after links are resolved (also a `composer.json` that points elsewhere), are not read.

## Trusted and untrusted folders

| | trusted folder (*Project: Trust This Folder*) | untrusted folder |
|---|---|---|
| routes, console commands | from `bin/console` when you open the Routes pane, *Go to Route* or *Run Console Command* (complete: bundles, imports, prefixes); the source until then | from the source only (`#[Route]`, `config/routes*.yaml`, `#[AsCommand]`) |
| go to definition, hover, completion | from the source | from the source |
| services, autowiring | from `bin/console` when you run *Go to Service* or *Show Autowiring* (complete: bundles, compiler passes); the source until then | from the source only (`config/services*.yaml`, attributes) |
| *Run Console Command* | runs `php bin/console <command>` | says the folder is not trusted and runs nothing |
| entity diagram, uses of a template | from the source | from the source |

No PHP process is started in an untrusted folder, whatever the setting `live` says.

## What needs which editor

* The plugin needs **editor 0.10.1** (plugin API 1.9: `ctx.project_files()` and fallback
  definition providers). On 0.10.0 it is refused with that message.
* The Routes pane opens about 360 wide in its own column on **editor 0.10.2 or newer**
  (`"width"` in the manifest; older editors ignore it and show a warning in the Plugins log). A
  pane layout saved earlier wins: *View: Reset Pane Layout* applies the width.
* PHP and Twig files are *recognised* by the **`php` pack** (editor 0.10.0). Without it there
  is no PHP or Twig syntax: those files do not wake the plugin and their hover, completion
  and go to definition are not offered. What still works: every command (running one wakes
  the plugin), the Routes pane, the entity diagram, console commands, and go to definition
  for Stimulus attributes in `.html` files. Install the `php` pack for the full set.

## How it reads the project

**From the source** - always, and nothing of the project runs:

* routes: `#[Route]` attributes on controllers (the class's prefix and name prefix, the
  default names Symfony gives routes without one) and the plain entries of
  `config/routes.yaml` and `config/routes/*.yaml` (`path` + `controller`);
* templates: the `*.twig` files below `templates/`;
* console commands: `#[AsCommand]`;
* Doctrine entities: `#[ORM\Entity]` classes with their `#[ORM\Column]` and association
  attributes.

Only the folders of `composer.json`'s `autoload` (`src/`) are read for these - never `vendor/`
or `var/`. The reading is light, not a PHP parser: routes built in PHP code, imported with a
prefix, or coming from a bundle are not seen.

**From `bin/console`** - in a **trusted** folder (*Project: Trust This Folder*) with
`symfony_map.live` on, routes come from `php bin/console debug:router --format=json` and
commands from `list --format=json`: complete, including bundles, prefixes and YAML / XML /
PHP route files. Running the console runs the project's code, so:

* only in a trusted folder; without PHP, or in an untrusted folder, the source reading above
  keeps working;
* only when you ask: the command that opens the Routes pane, *Go to Route*, the command
  picker, *Run Console Command*, *Refresh*. A pane restored at start, a save, a change of
  settings or of trust, hover, completion and go to definition never start it: the pane keeps
  the last list with a first row saying it may be out of date (or shows what the source says
  when there is none), and hover and the like use the console's list only while it is fresh;
* one console per project at a time; closing what waits for it ends the process and its
  children;
* with a time limit (`timeout`), the whole process tree ended when it runs out, and its output
  cut at 4 MB;
* the PHP is found as the `php` pack finds it: the setting `php`, a bare name only in the
  `PATH` folders (never in the project), on Windows with `.exe` added.

PHP in a container, or the Symfony CLI: set `symfony_map.console_command` in your **user**
settings to the whole command (the arguments of the call follow it); `php` and `console` are
then not used:

```jsonc
"symfony_map": {
  "console_command": ["docker", "compose", "exec", "-T", "php", "php", "bin/console"]
  // or ["symfony", "console"]
}
```

`symfony_map.php` is just the PHP program (a name or a path; a space in the path is fine).
These are machine settings: in a folder you did **not** trust, a project's own settings never
choose the program that runs (and nothing runs there anyway); in a trusted folder the project's
settings count as yours, which is what trusting means.

What was read is kept until a PHP, Twig or YAML file of the project is saved, the editor's
list of files changes, a `symfony_map` setting or the folder's trust changes, or you run
**Symfony: Refresh**. File texts kept for lookups are bounded and freed by one timer after two idle minutes; reading the whole project for the routes stops after 30 s or when the editor cancels it.

## What you get

### Route names and template names (PHP and Twig)

In `path('blog_show')`, `url(...)`, `$this->generateUrl(...)`, `$this->redirectToRoute(...)` and
`$router->generate(...)` the first string is a **route name**; any quoted string that ends in
`.twig` is a **template name** (`render('blog/show.html.twig')`, `{% extends %}`,
`{% include %}`, `{{ include() }}`, `#[Template]`).

* **Go to definition** (F12 or Ctrl+click when the editor setting `editor.ctrl_click` is `definition` (editor 0.10.2+)): a route name opens its controller action, a template name the
  template file.
* **Hover**: the route's methods, path and controller, or the template's file - and
  *not found* when there is none (a typo; no similar name is guessed).
* **Completion**: inside the quotes of a route call the route names (with their path),
  after `render(` / `extends` / `include` ... the template names.

### Go to definition for the rest (PHP, Twig, HTML; a fallback)

| On | Opens |
|---|---|
| a Twig function, filter or test (`{{ x\|price }}`, `area(2, 3)`) | the project's extension that registers it: the method of `new TwigFunction('name', [$this, 'method'])` (also `$this->m(...)`), or the method under `#[AsTwigFunction]` / `#[AsTwigFilter]` / `#[AsTwigTest]`. Extensions in `vendor/` are not read |
| `'@Shop/menu.html.twig'` | the bundle's template: `vendor/`, a bundle inside the project (the folder of `ShopBundle.php`), `templates/bundles/`, the `paths` of `config/packages/twig.yaml` |
| `'user.form.name'\|trans`, `t('...')`, `$translator->trans('...')`, `new TranslatableMessage('...')`, a form's `'label' => 'user.name'` | the key in every file of the `translations` folders that has it (YAML nested or dotted, XLIFF, PHP, JSON) - a list titled `messages.pl - the text` when there are several; the domain given in the call comes first |
| `asset('images/logo.png')` | the file in `public/` or `assets/` |
| `data-controller="hello"`, `data-action="click->hello#greet"`, `data-hello-target="name"`, `stimulus_controller('hello')` | the Stimulus controller in `assets/controllers`, its method, its `static targets` (also in plain HTML files) |

### Services, parameters and environment variables

In the YAML files below `config/`, in PHP strings, in Twig and in `.env` files:

| On | Go to definition opens |
|---|---|
| `'@app.mailer'`, `alias: app.mailer`, `#[Autowire(service: 'app.mailer')]`, `->get('app.mailer')` | the service's class, and its declaration in `config/` (a list when there are both) |
| `App\Pay\Gateway` in YAML (a key, `class:`, a factory's `Class::method`) | the class or method, also in `vendor/` |
| `'%app.currency%'`, `getParameter('app.currency')`, `#[Autowire(param: 'app.currency')]`, `parameter('app.currency')` in Twig (Symfony has no such function; many applications add one) | the line of `parameters:` that sets it |
| `'%env(resolve:MAILER_DSN)%'`, `#[Autowire(env: 'X')]`, `$_ENV['X']`, `getenv('X')`, `${X}` in `.env` | the assignment in every `.env` file that has it, in the order Symfony reads them |
| the name in an assignment of a `.env` file | where the variable is used |

* **Hover** tells a service's class, tags and declaration, a parameter's value, and which `.env`
  files set a variable. The value of a variable is **not shown** when it comes from a `*.local`
  file or its name looks like a secret (`..._KEY`, `SECRET`, `TOKEN`, `PASS...`); the password in
  a URL is blanked.
* **Hover on an injected variable** (`$gateway` in a constructor, `$this->gateway` in the class, a
  controller action's argument) tells which service Symfony passes and why: *alias of the type*,
  *alias named $backupGateway*, *the only implementation*, *bind*, `#[Autowire]`, `#[Target]`, a
  decorator.
* **Completion**: service ids after `@` and in `#[Autowire(service: '...')]`, parameters and
  `env(...)` after `%`, variable names in `%env(...)%` and `#[Autowire(env: '...')]`.

The source reading knows `config/services*.yaml`, `config/services/` and `config/packages/` (with
`when@dev`; what only another environment has never wins), the files they name under `imports:`
(files, folders and patterns, among the files the editor lists), `resource` folders with `exclude`,
`bind`, `#[AsAlias]`, `#[AsDecorator]`, `#[Exclude]` and interfaces with one implementation. For
the services of bundles run *Go to Service* or *Show Autowiring* once in a trusted folder: the
console's answer is kept, and after a save it still tells the bundles' services while the
project's own are read from the source again.

Of the other files directly in `config/` (`config/modules_defaults.yaml`) and their imports the
parameters are read too, because a project's own `Kernel.php` may load them. When a parameter is
set in several files, the one in the places above wins; what PHP code chooses while it runs (the
configuration of one client, say) is not known.

### Commands

| Command | Does |
|---|---|
| **Symfony: Go to Route** | pick a route by name or path, open its action |
| **Symfony: Go to Service** | pick a service by its id or class, open its class (the project's own first) |
| **Symfony: Show Autowiring** | everything Symfony injects into the class at the caret - constructor, `#[Required]` methods, a controller's actions - with the service, parameter or variable and the reason; the parameter at the caret comes first, Enter opens the service's class |
| **Symfony: Uses of an Environment Variable** | where the variable at the caret (or a picked one) is read: `config/`, PHP code, compose files |
| **Symfony: Toggle Routes Pane** | the *Symfony Routes* pane (it follows the editor's theme; the project's routes first, the framework's `_...` last; the command asks the console in a trusted folder): every route with methods and path; type to filter, Enter or a double click opens the action |
| **Symfony: Uses of This Template** | where the tab's template (or the template name at the caret) is rendered by a controller, or extended / included by another template |
| **Symfony: Show Entity Diagram** | the Doctrine entities as an ER diagram (Mermaid) in a Markdown tab with its preview: columns, primary keys, associations - each association once, from its owning side. No database is contacted |
| **Symfony: Run Console Command** | pick a console command, run `php bin/console <command> --no-interaction` in the project folder, show its output in a new tab. Trusted folders only; commands that need arguments or ask questions are better run in the terminal |
| **Symfony: Refresh** | read the project again |

The command ids are `symfony_map.go_to_route`, `symfony_map.go_to_service`,
`symfony_map.show_autowiring`, `symfony_map.uses_of_env_variable`, `symfony_map.toggle_routes_pane`,
`symfony_map.uses_of_template`, `symfony_map.show_entity_diagram`,
`symfony_map.run_console_command` and `symfony_map.refresh`. None has a key binding; add your
own in the key bindings file, e.g.
`{"keys": ["ctrl+alt+r"], "command": "symfony_map.go_to_route"}`.

## Settings

| Setting | Default | |
|---|---|---|
| `live` | `true` | ask `bin/console` in a trusted folder (off: the source only) |
| `php` | `"php"` | the PHP program that runs `bin/console`: a name or a path (machine setting) |
| `console_command` | `[]` | the whole command instead of `php` + `console`, as a list (machine setting) |
| `console` | `"bin/console"` | the console script, relative to the project folder (machine setting) |
| `timeout` | `30` | seconds a `bin/console` call that reads the project may take |
| `command_timeout` | `120` | seconds a command started with *Run Console Command* may run |

Write them as `"symfony_map": {"live": false}` in `settings.jsonc`, or per project in
`.untitled/project.json` (`"settings"`).

## Limits

* Routes in annotations (`@Route` docblocks), in XML or built in PHP are only seen by the
  live reading.
* Services configured in PHP or XML files (`config/services.php`), by a bundle or by a compiler
  pass are only seen by the live reading. The same goes for services in a YAML file that only
  PHP code loads.
* Twig extensions and bundle code in `vendor/` are not searched; blocks, macros and PHP classes
  are the language servers' (`twiggy`, `intelephense`).
* The entity diagram reads attributes only - not XML / YAML mappings, not embeddables'
  columns inside their owner.
* A go-to-definition search stops after 4.5 s and then answers with nothing (never with a
  partial list); a tab over 1 MB is not searched. The reading of the whole project for the
  routes and the diagram stops after 30 s.
* Routes of a `resource` import with a `prefix` / `name_prefix` (controllers imported from a
  directory) are not applied to the source reading: a hover then says the route is not known
  to the source reading, and the console's list has it.
