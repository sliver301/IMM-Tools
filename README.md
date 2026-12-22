<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.png">
  <img src="assets/banner.png" alt="imm-tools: less clicking, more designing" width="100%">
</picture>
</p>
<p align="center">
<img alt="pyRevit" src="https://img.shields.io/badge/pyRevit-extension-E8590C?style=flat-square">
<img alt="Revit" src="https://img.shields.io/badge/Autodesk-Revit-1E2A44?style=flat-square">
<img alt="Python" src="https://img.shields.io/badge/IronPython-2.7-3776AB?style=flat-square&logo=python&logoColor=white">
<a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-22C55E?style=flat-square"></a>
<img alt="Status" src="https://img.shields.io/badge/status-work%20in%20progress-F97316?style=flat-square">
<img alt="Built with AI" src="https://img.shields.io/badge/built%20with-Claude%20AI-D97757?style=flat-square">
</p>

**IMM Tools** adds an **IMM** tab to the Revit ribbon with focused tools for the jobs that
eat time every day: taming imported DWGs, cleaning up grid bubbles, driving the section box, switching view
visibility without opening Visibility/Graphics again and again, and keeping worksets tidy.

Every button has a short hover tooltip and a small animated clip that shows how to use it, so you
can learn the tools from inside Revit.

> [!NOTE]
> IMM Tools is a work in progress. Tools are added and refined as they are tested on real projects.

## Contents

- [Tools](#tools)
- [Install](#install)
- [Update and uninstall](#update-and-uninstall)
- [Made with AI](#made-with-ai)
- [Feedback](#feedback)
- [Acknowledgements](#acknowledgements)
- [License](#license)

## Tools

Panels appear on the **IMM** tab in this order. Hover any button for a short tip and an animated preview.

### Modeling

Grid, level and parameter housekeeping across many views.

| | Tool | What it does |
|:-:|---|---|
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Modeling.panel/Bubble%20Control.pushbutton/icon.dark.png"><img src="IMM.tab/Modeling.panel/Bubble%20Control.pushbutton/icon.png" width="40" alt=""></picture> | **Bubble Control** | Pick which grid and level bubbles show in many views at once from a visual plan/section diagram, and align their ends. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Modeling.panel/Find%20%26%20Replace.pushbutton/icon.dark.png"><img src="IMM.tab/Modeling.panel/Find%20%26%20Replace.pushbutton/icon.png" width="40" alt=""></picture> | **Find & Replace** | Find and replace text in any parameter, with prefix/suffix, match case and a before/after preview. |

### View

Saved Visibility/Graphics presets and quick visibility switches.

| | Tool | What it does |
|:-:|---|---|
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/View.panel/VV.stack/IMM%20VV%20Apply.pushbutton/icon.dark.png"><img src="IMM.tab/View.panel/VV.stack/IMM%20VV%20Apply.pushbutton/icon.png" width="40" alt=""></picture> | **Apply VV** | Apply your saved 2D or 3D Visibility/Graphics set to the active view. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/View.panel/VV.stack/IMM%20VV%20Temp.pushbutton/icon.dark.png"><img src="IMM.tab/View.panel/VV.stack/IMM%20VV%20Temp.pushbutton/icon.png" width="40" alt=""></picture> | **Temp VV** | Work in Revit's temporary view mode so every VV change is undone when you exit. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/View.panel/VV.stack/IMM%20VV%20Settings.pulldown/icon.dark.png"><img src="IMM.tab/View.panel/VV.stack/IMM%20VV%20Settings.pulldown/icon.png" width="40" alt=""></picture> | **VV Settings** | Save the active view as your 2D or 3D set, or copy it into the matching set. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/View.panel/Display.stack/IMM%20VV%20Categories.pushbutton/icon.dark.png"><img src="IMM.tab/View.panel/Display.stack/IMM%20VV%20Categories.pushbutton/icon.png" width="40" alt=""></picture> | **Categories** | A quick list to show or hide categories, links and DWGs in the view, applied as you click. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/View.panel/Display.stack/IMM%20VV%20Annotations.pushbutton/icon.dark.png"><img src="IMM.tab/View.panel/Display.stack/IMM%20VV%20Annotations.pushbutton/icon.png" width="40" alt=""></picture> | **Annotations** | Show or hide every annotation category in one click. |

### Section Box

A faster section box for 3D views.

> [!NOTE]
> The Section Box tools are heavily inspired by **COINS Auto-Section Box** by COINS. The idea and workflow come from their plugin. The code here is written from scratch.

| | Tool | What it does |
|:-:|---|---|
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/Create.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/Create.pushbutton/icon.png" width="40" alt=""></picture> | **Create** | Box the selection with an offset, linked models included. With nothing selected: drag a rectangle in a plan, or click elements (host or linked) in 3D. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/View.stack/Box%20View.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/View.stack/Box%20View.pushbutton/icon.png" width="40" alt=""></picture> | **Box View** | Section box the plan, section or elevation you are in, like ViewCube > Orient to View. Also on the right-click menu of viewports and Project Browser views (Revit 2025+). |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/View.stack/Toggle.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/View.stack/Toggle.pushbutton/icon.png" width="40" alt=""></picture> | **Toggle** | Turn the section box on or off and remember its size. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/View.stack/History.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/View.stack/History.pushbutton/icon.png" width="40" alt=""></picture> | **History** | The last section boxes made in the model, with snapshots. Click one to go back to it, pin or save it. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/Adjust.stack/Grow.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/Adjust.stack/Grow.pushbutton/icon.png" width="40" alt=""></picture> | **Grow** | Enlarge the box on all sides by one step. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/Adjust.stack/Shrink.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/Adjust.stack/Shrink.pushbutton/icon.png" width="40" alt=""></picture> | **Shrink** | Shrink the box on all sides by one step. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/Adjust.stack/Saved.pulldown/Save%20Box.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/Adjust.stack/Saved.pulldown/Save%20Box.pushbutton/icon.png" width="40" alt=""></picture> | **Save Box** | Save the current box under a name. In the **Saved** menu. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/Adjust.stack/Saved.pulldown/Load%20Box.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/Adjust.stack/Saved.pulldown/Load%20Box.pushbutton/icon.png" width="40" alt=""></picture> | **Load Box** | Go back to a saved box. In the **Saved** menu. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Section%20Box.panel/Settings.pushbutton/icon.dark.png"><img src="IMM.tab/Section%20Box.panel/Settings.pushbutton/icon.png" width="40" alt=""></picture> | **Settings** | Set the offset, the grow/shrink step and the orientation mode. Found in the panel's slide-out. |

### CAD

Control imported and linked DWG files without leaving the view.

| | Tool | What it does |
|:-:|---|---|
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/CAD.panel/DWG%20Layer%20Visibility.pushbutton/icon.dark.png"><img src="IMM.tab/CAD.panel/DWG%20Layer%20Visibility.pushbutton/icon.png" width="40" alt=""></picture> | **Layer Visibility** | Show or hide DWG layers in one or many views, with search and reset. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/CAD.panel/DWG%20Layers.stack/IMM%20Isolate%20Layer.pushbutton/icon.dark.png"><img src="IMM.tab/CAD.panel/DWG%20Layers.stack/IMM%20Isolate%20Layer.pushbutton/icon.png" width="40" alt=""></picture> | **Isolate Layer** | Click a line to keep its layer and hide every other layer of that DWG. Ctrl+click keeps several. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/CAD.panel/DWG%20Layers.stack/IMM%20Color%20Layer.pushbutton/icon.dark.png"><img src="IMM.tab/CAD.panel/DWG%20Layers.stack/IMM%20Color%20Layer.pushbutton/icon.png" width="40" alt=""></picture> | **Color Layer** | Show the layers you click in red and the rest in grey. Shift+click for settings. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/CAD.panel/DWG%20Layers.stack/IMM%20Reset%20Isolate.pushbutton/icon.dark.png"><img src="IMM.tab/CAD.panel/DWG%20Layers.stack/IMM%20Reset%20Isolate.pushbutton/icon.png" width="40" alt=""></picture> | **Reset Layers** | Undo Isolate Layer and Color Layer, for one DWG or all of them. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/CAD.panel/DWG%20Style.stack/IMM%20DWG%20Style.pushbutton/icon.dark.png"><img src="IMM.tab/CAD.panel/DWG%20Style.stack/IMM%20DWG%20Style.pushbutton/icon.png" width="40" alt=""></picture> | **DWG Style** | Give a whole DWG one line color and line weight in the active view. The DWG file is untouched. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/CAD.panel/DWG%20Style.stack/IMM%20DWG%20Style_Reset.pushbutton/icon.dark.png"><img src="IMM.tab/CAD.panel/DWG%20Style.stack/IMM%20DWG%20Style_Reset.pushbutton/icon.png" width="40" alt=""></picture> | **Style Reset** | Clear those color and weight overrides. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/CAD.panel/DWG%20Style.stack/IMM%20Draw%20Layer.pushbutton/icon.dark.png"><img src="IMM.tab/CAD.panel/DWG%20Style.stack/IMM%20Draw%20Layer.pushbutton/icon.png" width="40" alt=""></picture> | **Draw Layer** | Switch DWGs between Background and Foreground: the selection, the view, or (Shift+click) the whole file. |

### Worksets

Keep elements on the right workset while you model. Work in progress.

| | Tool | What it does |
|:-:|---|---|
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Worksets.panel/Live%20Watcher.smartbutton/icon.dark.png"><img src="IMM.tab/Worksets.panel/Live%20Watcher.smartbutton/icon.png" width="40" alt=""></picture> | **Live Watcher** | Moves new elements to their mapped workset automatically. Green = on, red = off. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Worksets.panel/Workset%20Tools.stack/Manager.pushbutton/icon.dark.png"><img src="IMM.tab/Worksets.panel/Workset%20Tools.stack/Manager.pushbutton/icon.png" width="40" alt=""></picture> | **Manage** | Worksets, workset filters (any category on a workset, Lines included), Review and Activity in one window that stays open while you work in Revit and updates when you come back to it. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Worksets.panel/Workset%20Tools.stack/Review.pushbutton/icon.dark.png"><img src="IMM.tab/Worksets.panel/Workset%20Tools.stack/Review.pushbutton/icon.png" width="40" alt=""></picture> | **Review** | Opens the Manager on its Review page: elements on the wrong workset first, then approved ones. Move, approve, select or show them. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Worksets.panel/Workset%20Tools.stack/Check.pushbutton/icon.dark.png"><img src="IMM.tab/Worksets.panel/Workset%20Tools.stack/Check.pushbutton/icon.png" width="40" alt=""></picture> | **Check** | Looks for elements on the wrong workset now (the check that runs after open and sync). A notice lists them to transfer, review or approve. |
| <picture><source media="(prefers-color-scheme: dark)" srcset="IMM.tab/Worksets.panel/Settings.pushbutton/icon.dark.png"><img src="IMM.tab/Worksets.panel/Settings.pushbutton/icon.png" width="40" alt=""></picture> | **Settings** | Your personal workset settings (this PC only). Found in the panel's slide-out. |

## Install

**With the installer (recommended):**

1. Install [pyRevit](https://github.com/pyrevitlabs/pyRevit/releases) if you don't have it, and close Revit.
2. Download `IMM-Setup-v….exe` from the [latest release](https://github.com/sliver301/IMM-Tools/releases/latest) and run it.
   The file is not signed, so Windows may ask you to confirm (**More info > Run anyway**).
3. Open Revit.

The installer checks that pyRevit is there, puts IMM in `%APPDATA%\pyRevit\IMM` and adds that folder to pyRevit's
extension paths. If you can't run the `.exe`, the release also has a zip with a script that does the same.

**With the pyRevit CLI** (needs internet access to GitHub):

```
pyrevit extend ui IMM https://github.com/sliver301/IMM-Tools.git
```

**Manually:**

1. Download this repository (**Code > Download ZIP**) and unzip it.
2. Rename the unzipped folder to `IMM.extension`.
3. Put it in a folder of your choice, for example `%APPDATA%\pyRevit\Extensions\`.
4. In Revit, open **pyRevit > Settings > Custom Extension Directories**, add the folder that
   *contains* `IMM.extension`, save, and reload pyRevit.

The **IMM** tab appears on the ribbon.

### Requirements

- Autodesk Revit
- [pyRevit](https://github.com/pyrevitlabs/pyRevit), a recent version

## Update and uninstall

- **Update:** IMM looks for a new release once a day and offers to install it. You can also run a newer installer yourself;
  your settings are kept and the old version is backed up.
- **Update a manual install:** replace the `IMM.extension` folder with the new version, then fully close and reopen Revit. A plain pyRevit reload can keep old
  button names after tools are renamed.
- **Uninstall:** delete the `IMM.extension` folder and restart Revit.

Your personal settings are stored in pyRevit's config and in the extension's `data` folder.

## Made with AI

IMM Tools is built in close collaboration with an AI assistant,
[Claude](https://www.anthropic.com/claude) by Anthropic.

- **The ideas, the workflow and the testing are human.** Each tool starts from a real, repeated task
  in Revit work, and every tool is tried in Revit on real projects before it is released.
- **Most of the code, the icons and this README were written by Claude**, guided by those
  requirements, then reviewed and corrected through test-and-fix rounds in Revit.
- **AI-written code can still have bugs.** Try new tools on a copy of your model first, and please
  report anything odd (see [Feedback](#feedback)).

This is shared openly so others can see what an engineer plus an AI assistant can build for their own
daily workflow.

## Feedback

Found a bug or have an idea for a tool? Open an
[issue](https://github.com/sliver301/IMM-Tools/issues) with the tool name, your Revit version and,
if possible, the error text from the pyRevit output window.

## Acknowledgements

- **COINS Auto-Section Box** by COINS: the concept behind the Section Box panel. The original add-in is no longer available, but the idea lives on here.
- **[pyRevit](https://github.com/pyrevitlabs/pyRevit)**: the framework that makes IMM Tools possible.

## License

[MIT](LICENSE) © 2026 Islam Abohadia
