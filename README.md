# Sleeping Gods – Companion

An unofficial Windows plugin for [ParaFactor Board](https://github.com/Parafactor-Board/board) that displays your scanned maps and reads the Hungarian storybook aloud while you play the physical board game. You need your own copy of the game. No game maps or storybook pages are included.

## Getting started

1. In ParaFactor Board, choose **Install games…** and install **Sleeping Gods**.
2. Open **Manage maps** to import your own scans. You can build animated maps locally without an API key.
3. In **Process storybook**, add a PDF of your Hungarian storybook. Install the Hungarian OCR language feature in Windows for offline recognition. Compare the text and section links with the scan before marking a page as verified.
4. Open **Companion** to control the atlas and narrator. Use the launcher's table display settings to choose a monitor and adjust the visible area.

The interface supports English and Hungarian. Story recognition, branching rules and narration are designed for the Hungarian edition.

## Fullscreen map area

In **Companion → Map → Fullscreen map area**, adjust **Size** from 25% to 100% of the calibrated display width and height. Below 100%, use the horizontal and vertical sliders to position the borderless map. Changes apply live in fullscreen and are saved when you release the slider. **Reset** restores the full calibrated area. Map zoom, windowed mode, the narrator and other games are unaffected.

## Optional AI proofreading

In **Process storybook**, choose GPT-5.4 (default), GPT-5.4 mini or GPT-4.1 mini and select **Proofread with AI…**. The confirmation shows the model and an estimate for that page. This uses the same OpenAI key as the map builder (see **Keys and server addresses**). After confirmation, the plugin sends just the displayed page image, its number and current text including unsaved edits, with the [Hungarian proofreading prompt](story_prompt.hu.md), to OpenAI. Each request may incur charges. Cancelling after upload cannot revoke that request. PDF import and local OCR do not use this service.

Compare the highlighted changes and check uncertain details against the scan, especially choices, numbers and links. **Use in editor** updates only the draft. Use **Ctrl+Z** to undo or **Save** to update the book. Pages with manual highlights cannot be replaced this way. The AI never marks a page as verified.

### Whole-book proofreading

Choose **AI · Entire book…** to see the remaining pages and an approximate USD estimate before uploading. Changing the model updates the estimate for pending pages only. Completed suggestions retain their model labels and are not sent again. Blank, manually edited, verified and highlighted pages and missing scans are skipped. The estimate uses the selected model's standard input and output rates, approximate Hungarian text lengths and image sizing. This is not a spending cap. Check [current pricing](https://developers.openai.com/api/docs/pricing) before starting.

After confirmation, requests run one page at a time. **Stop** finishes the current request; an error stops the run without automatic retries. Completed suggestions are saved separately in the local story database. Reopen the window to resume, skipping completed pages whose text and source are unchanged.

Use **Compare** to review a result in the editor without another upload. **Save together** requires separate confirmation and excludes unchanged or flagged suggestions. It creates a local SQLite backup in `userdata/sleeping-gods/backups` and updates the book and section index in one transaction. Check the links in **Review book** afterwards. Backups and exports can contain scans, transcripts, AI suggestions and private campaign data; keep them private.

## Removing storybook pages

In **Process storybook → Delete pages…**, the current page is selected by default. Use Ctrl+click for individual pages, Shift+click for a range, or **Select all** for the whole book. Check the selection and confirm **Delete selected…**. This removes the selected transcripts, corrections and highlights permanently. Export a copy first if you want to keep them.

The remaining pages keep their printed numbers. The narrator's section index is rebuilt, so links to deleted sections can appear as missing. Original PDFs and scans, maps, pins, campaigns and log entries are not deleted.

## Sailing from the narrator

The table display does not need a touchscreen. Choose **Board ship** or **Return to the ship** in either narrator window. Enter the printed location number on the ship keypad and press **✓**. The atlas switches sheets if needed, moves the ship and zooms in. If you have imported the corresponding story section, it opens automatically. Otherwise the ship still travels and the keypad stays open.

The first trip uses Windows OCR to find red numbered circles on your local scans. The index stays in memory until you close the Companion or change the scans. A manual pin takes precedence over OCR. Missing or ambiguous numbers do not move the ship. A story-only jump (such as `H1.3`) or a choice in a passage does not move it either.

The table display renders a small 3D steamer locally. It follows the course, leaves a wake and stays beside the location number when it docks. The animated trail favours water but is only a visual aid. Use the printed map and physical game rules to decide where you may travel and resolve any hazards.

When a trip crosses several connected spreads, the map zooms out to show the whole route, then zooms in at the destination. The temporary overview uses your numbered scans in world-map order. If a connecting scan is missing or unreadable, the ship enters on the destination spread instead. Click the overview to skip the animation.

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

## Keys and server addresses

The plugin does not store API keys or server addresses. Enter them once in the launcher's **Services…** window, which needs ParaFactor Board 26.12.24001 or later. Every game uses the same entries: one OpenAI key serves the map builder, AI proofreading and the OpenAI voice, here and in the other games. The same window holds the ElevenLabs, Azure Speech (with its region) and Google Cloud TTS keys, and the address and optional key of your own XTTS or OpenAI-compatible speech server.

The **Voices** dialog and the map builder only show whether a key is set and which server is used. Changes in the launcher take effect the next time a voice or an upload starts. If no OpenAI key is entered, `OPENAI_API_KEY` is used.

Permission to send text to your own speech server applies to the address shown when you gave it. After changing the address in the launcher, tick the permission in **Voices** again.

Keys saved by earlier versions in Windows Credential Manager are no longer read. Enter them again in the launcher. You can remove the old `ParaFactor Board/sleeping-gods/…` entries in Windows Credential Manager.

## Moving to another computer

The plugin stores your data under `userdata/sleeping-gods` in the launcher's data folder. Keep your original scans available: the story editor references them and the exporter copies them into your archive.

Use ParaFactor Board 26.12.20001 or later on both computers. Close the plugin and click **Export…** on its launcher card. On the other computer, install the plugin, click **Import…** and choose the ZIP file. The launcher backs up and replaces files and databases with matching names. Campaigns, notes and keywords travel with the story database. Import replaces that database rather than merging campaigns.

## Privacy

Keep your exported ZIP private. It can contain personal data, original scans and game material. API keys and server addresses are not part of it: the launcher's **Services…** window has its own export. If you include the keys there, that file contains them in readable form. If you choose an external image generation or speech service, the relevant image or text may be sent to that provider.
