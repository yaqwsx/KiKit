# Present

Present is a collection of functions providing various ways to present KiCAD
boards. The main one is a simple page generator which can be used in continuous
integration to build pages where your users and collagues can download the
automatically generated panels.

## Requirements

In order to generate presentation pages you will need to install
[PcbDraw](https://github.com/yaqwsx/PcbDraw) 1.5.0 or newer into the same Python
environment as KiKit, e.g., via `pip install "kikit[present]"`. PcbDraw is
required even when you don't present any boards as it also renders the page
template.

The boards are drawn by PcbDraw. Choose the look via `--renderer`:

- `plot` (default) makes a stylized 2D drawing. It shows V-cuts from the layer
  `Cmts.User`. It requires Inkscape or, on Linux and macOS, librsvg.
- `render` makes a 3D render via `kicad-cli`, so it doesn't need Inkscape. It
  shows the layers selected in the plot settings of the board; therefore, V-cuts
  are usually not visible. Components without an available 3D model are silently
  left out, so make sure you have the KiCAD 3D model libraries installed. Note
  that PcbDraw 1.5.0 can crop boards with a dark soldermask too much on KiCAD 9
  and that it ignores the soldermask color on KiCAD 10.

## Template name/path resolution

The template argument is either a name of a built-it template or a path to a
directory with a user-defined template. During the name resolution the first
test is for the user-defined template; i.e., check if the name provided by the
user is a directory path and the directory contains the file `template.json`. If
not, try to resolve the name as the name of the built-in template.

## What is a template?

A template is a directory containing template files. There is a single mandatory
file common to all template types `template.json`. An example of such file follows:

```
{
    "type": "HtmlTemplate",
    "resources": ["css/*.css"]
}
```

The key `type` specifies what kind of template it is. Currently, only
`HtmlTemplate` is supported (see more info about them below). Then there is the
list of `resources` which are glob patterns for resource files which are copied
to the output directory when rendering the template.

### HtmlTemplate

Expects an `index.html` file in the root of the template. The file is written in
a subset of the [Handlebars](https://handlebarsjs.com/) language (see below) and
receives the following dictionary on render:

```
"repo": self.repository,
"gitRev": gitRev,
"gitRevShort": gitRev[:7] if gitRev else None,
"datetime": self.currentDateTime(),
"name": self.name,
"boards": self.boards,
"description": self.description
```

`boards` is a list of a dictionary with following keys:

- `name` name of the board
- `comment` comment for the board
- `front` path to render of the front side
- `back` path to render of the back side
- `gerbers` path to archive with gerbers
- `file` path to `kicad_pcb` file

The template is rendered by PcbDraw, see [its
documentation](https://github.com/yaqwsx/PcbDraw/blob/master/doc/populate.md#handlebars-template)
for the supported syntax. In short: `{{value}}`, `{{{html}}}`, `{{#if}}`,
`{{#unless}}`, `{{#each}}`, `{{else}}` and comments are supported. Inside
`{{#each boards}}`, names refer to the board; use `../` to reach the values
outside the loop, e.g., `{{../repo}}`. `description` is already HTML, so insert it
via `{{{description}}}`.

Unsupported syntax makes the rendering fail with an error. Note that older
versions of KiKit supported more of Handlebars (e.g., partials, `{{#with}}` or
`@index`), so custom templates using it have to be adjusted.

See the default template in `kikit/resources/present/templates/default` for a
starting point for custom templates.
