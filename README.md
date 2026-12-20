# Sleeping Gods – Companion

An unofficial Windows plugin for [ParaFactor Board](https://github.com/Parafactor-Board/board) that displays your scanned maps and reads the Hungarian storybook aloud while you play the physical board game. You need your own copy of the game. No game maps or storybook pages are included.

## Getting started

1. In ParaFactor Board, choose **Install games…** and install **Sleeping Gods**.
2. Open **Manage maps** to import your own scans. You can build animated maps locally without an API key.
3. In **Process storybook**, add a PDF of your Hungarian storybook. Install the Hungarian OCR language feature in Windows for offline recognition. Compare the text and section links with the scan before marking a page as verified.
4. Open **Companion** to control the atlas and narrator. Use the launcher's table display settings to choose a monitor and adjust the visible area.

The interface supports English and Hungarian. Story recognition, branching rules and narration are designed for the Hungarian edition.

## Sailing from the narrator

The table display does not need a touchscreen. Choose **Board ship** or **Return to the ship** in either narrator window. Enter the printed location number on the ship keypad and press **✓**. The atlas switches sheets if needed, moves the ship and zooms in. If you have imported the corresponding story section, it opens automatically. Otherwise the ship still travels and the keypad stays open.

The first trip uses Windows OCR to find red numbered circles on your local scans. The index stays in memory until you close the Companion or change the scans. A manual pin takes precedence over OCR. Missing or ambiguous numbers do not move the ship. A story-only jump (such as `H1.3`) or a choice in a passage does not move it either.

The table display renders a small 3D steamer locally. It follows the course, leaves a wake and stays beside the location number when it docks. The animated trail favours water but is only a visual aid. Use the printed map and physical game rules to decide where you may travel and resolve any hazards.

## Campaigns and the ship's log

Open **Companion → Ship's log → New campaign…** and give your game a name. If you are already playing, you can start from your current position or begin a fresh journey. Each campaign has its own log. Playing without a campaign is still possible.

The Companion automatically saves the map sheet, rotation, ship marker, game mode and current story branch. The log records visits and decisions from both narrator windows. Add notes and keywords manually using **+** or Enter. Keywords are reminders, not automatic decisions about cards or tests.

When a visible rule checks a keyword, both narrator windows show whether the current campaign lists it. A missing entry is not proof that you lack the card. Check your physical cards and choose the appropriate answer yourself. Editing the log updates the hint without interrupting narration. Only the current passage is checked; unopened choices stay hidden.

The reader highlights recognized tests, costs, rewards and quest instructions in the Hungarian transcript. These cues do not change your inventory. Verify uncertain numbers and icons against the printed page.

The separate **Player window** has its own **Ship's log** button. It opens the same live log on that display, including in fullscreen. Use **Back to narrator** or **Esc** to return to your passage without undoing a choice.

After restarting, select the campaign and press **Resume**. This restores the current branch without starting narration. **Back** can retrace up to 64 saved steps without erasing log entries. If a section has been edited or a map cannot be matched by filename, the Companion warns you before resuming. **Close campaign** leaves the campaign without deleting it.

## Music and ambience

In **Companion → Soundscape**, press **Play** to start the background audio. The music and environmental sounds are synthesized locally. They need no recordings, API key or internet connection.

**Automatic** uses the map's detected terrain and weather near a selected location or ship, and Hungarian keywords in the currently visible passage. You can override it with **Sea**, **Forest**, **Storm**, **Mystery** or **Battle**. Adjust the two volume sliders separately, or set either to zero to mute that layer. **Lower volume during narration** brings the background back up after the narrator stops.

Your selection and levels are saved with the atlas settings. Playback starts off each time you launch the Companion.

## Moving to another computer

The plugin stores your data under `userdata/sleeping-gods` in the launcher's data folder. Keep your original scans available: the story editor references them and the exporter copies them into your archive.

Use ParaFactor Board 26.12.20001 or later on both computers. Close the plugin and click **Export…** on its launcher card. On the other computer, install the plugin, click **Import…** and choose the ZIP file. The launcher backs up and replaces files and databases with matching names. Campaigns, notes and keywords travel with the story database. Import replaces that database rather than merging campaigns.

## Privacy

Keep your exported ZIP private. It can contain personal data, original scans and game material. API keys are not transferred. If you choose an external image generation or speech service, the relevant image or text may be sent to that provider.
