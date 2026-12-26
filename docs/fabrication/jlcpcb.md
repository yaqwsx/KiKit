# Fabrication: JLC PCB

The basic usage of this exporter is:
```
kikit fab jlcpcb [OPTIONS] BOARD OUTPUTDIR
```

When you run this command, you will find file `gerbers.zip` in `OUTPUTDIR`. This
file can be directly uploaded to JLC PCB site. KiKit automatically detects the
number of layers. If you would like to include the project name in the archive
name, you can supply `--autoname`

If you want to name your files differently, you can specify `--nametemplate`.
This option takes a string that should contain `{}`. This string will be
replaced by `gerber`, `pos` or `bom` in the out file names. The extension is
appended automatically.

## Assembly

If you would also like to use the SMD assembly service, you have to specify
`--assembly` option and also provide the board `--schematic <schematics_file>`.
KiKit will generate two extra files: `bom.csv` (bill of materials) and `pos.csv`
(component placement). Use these two files when ordering the PCB assembly.

The files above will include all components on the board. You can override the
default field name with option `--field`. This option accepts a comma separated
list of names. The first found field is used. This can be used, e.g., for
configuration of the board via resistors. You can put field "LCSC" for all
components, then add fields "CFG1_LCSC" and "CFG2_LCSC" for some components.
Then invoke KiKit with option `--field CFG1_LCSC,LCSC` for configuration 1 or
`--field CFG2_LCSC,LCSC` for configuration 2.

You can exclude some of the components by specifying `--ignore <comma separated
list of references>`. You can also specify component field with name
`JLCPCB_IGNORE` (the value of the field does not matter) to exclude the
component from assembly. Also, if a component misses the order code field, KiKit
will show warning. When you pass option `--missingError`, KiKit will fail when
there is a component with missing order code. This might be useful in case when
you run KiKit in CI and you want to fail the build.

Note that when you order SMD assembly for a panel, you should specify panelized
board and the original schematics of a single board.

## Correction of the Footprint Position

It is possible that the orientation of footprints in your design does not match
the orientation expected by the SMD assembly service. There are two solutions:

- correct the orientation in the library or
- apply KiKit's orientation corrections.

The first option is not always feasible - e.g., when you use KiCAD's built-in
libraries or you are preparing a board for multiple fabrication houses and each
of them uses a different orientation.

KiKit allows you to specify the origin and orientation correction of the
position. Add `JLCPCB_CORRECTION` as a custom field on the **symbol in your
schematic**. The value will be read from the BOM data that KiKit extracts via the
`--schematic` option.

The field value is a semicolon separated tuple: `<X>;<Y>;<Rotation>` with values
in millimeters and degrees. **Rotation values are counterclockwise in degrees.**
For example, to rotate a component 90° clockwise, use `270` (or equivalently
`-90`). A value of `90` rotates 90° counterclockwise.

The X and Y correction values are in the **footprint's local coordinate system**
(relative to its current orientation on the board), not the board's global
coordinates. KiKit rotates the correction vector by the footprint's placement
angle before applying it. You can read the XY corrections by hovering cursor
over the intended origin in footprint editor and mark the coordinates. Usually,
you will need only the rotation correction.

The same correction is valid for both sides of the board: always read it from the
footprint editor, where the footprint is seen from its component side. Do not
change any sign for components on the bottom side.

**Note:** KiKit 1.8.1 and older applied the Y correction of bottom-side
components with the opposite sign. If you tuned it with such a version (either in
the component field or in a correction pattern file), flip the sign of Y. KiKit
prints a warning with the list of bottom-side components that have a Y
correction.

**Example:** A component appears rotated 90° clockwise from what it should be
after JLCPCB assembly. To fix this, set `JLCPCB_CORRECTION` to `0;0;90`. This
applies a 90° counterclockwise correction, cancelling out the error. If the
component also needs a 1 mm X offset in its local frame, use `1;0;90`.

## Correction Pattern Files

Specifying corrections for individual components can quickly become tedious. You
can also specify them for groups of components in a CSV file and pass it via
`--correctionpatterns <file>`:

```
"Pattern","X correction","Y correction","Rotation"
"^U101$",0,0,180
"^COS1333TR$",0,0,-90
":PinHeader_2x06_P2.54mm_",1.27,6.35,90
":SOIC-8_3.9x4.9mm_P1.27mm",0,0,-90
":SOT-23$",0,0,180
```

The corrections have the same meaning as in the correction field. The header is
optional.

The pattern is a regular expression. It is searched for in the reference, the
value and the footprint name (including the library, e.g.,
`Package_TO_SOT_SMD:SOT-23-5`) of the component; it applies when any of them
matches. In the example above, the first row matches the component `U101`, the
second one all components with value `COS1333TR` and the rest matches footprints.

The pattern can match anywhere in the text. Use `^` and `$` to match the
beginning and the end: `U10` also matches `U101`, and `:SOT-23` also matches
`SOT-23-5`.

The first matching row is used, so put specific patterns before the general ones.
The file is used only for components that have no correction field or have it
empty.

KiKit 1.8.1 and older used an extra column (part ID) after the pattern. The
column had no effect. KiKit still reads such files the original way, i.e., the
pattern is matched only against the beginning of the footprint name, and prints a
warning. To convert the file, remove the column and add `^` to the beginning of
the patterns (and of each alternative separated by `|`).

## Using Corrections to Configure Jumpers

If your board features solder jumpers you can use the corrections to specify
their default value. The solder jumper should be designed such it can fit a zero
Ohm resistor in suitable size. Then specify an order code of the zero Ohm
resistor for the jumper and adjust correction so it fits the default position.

Note that you can specify multiple correction fields by `--corrections <comma
separated list of correction field names>`. The first found correction field is
used. This allows you to keep several configuration of the solder jumpers in
your design e.g., in fields `JLCPCB_CORRECTION_CFG_1` and
`JLCPCB_CORRECTION_CFG_2`. Then you can simply change the board configuration by
calling kikit with `--corrections JLCPCB_CORRECTION_CFG_1,JLCPCB_CORRECTION` or
`--corrections JLCPCB_CORRECTION_CFG_2,JLCPCB_CORRECTION`.



