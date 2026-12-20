# Sleeping Gods – Companion

An unofficial Windows plugin for [ParaFactor Board](https://github.com/Parafactor-Board/board) that displays your scanned maps and reads the Hungarian storybook aloud while you play the physical board game. You need your own copy of the game. No game maps or storybook pages are included.

## Getting started

1. In ParaFactor Board, choose **Install games…** and install **Sleeping Gods**.
2. Open **Manage maps** to import your own scans. You can build animated maps locally without an API key.
3. In **Process storybook**, add a PDF of your Hungarian storybook. Install the Hungarian OCR language feature in Windows for offline recognition. Compare the text and section links with the scan before marking a page as verified.
4. Open **Companion** to control the atlas and narrator. Use the launcher's table display settings to choose a monitor and adjust the visible area.

The interface supports English and Hungarian. Story recognition, branching rules and narration are designed for the Hungarian edition.

## Moving to another computer

The plugin stores your data under `userdata/sleeping-gods` in the launcher's data folder. Keep your original scans available: the story editor references them and the exporter copies them into your archive.

Use ParaFactor Board 26.12.20001 or later on both computers. Close the plugin and click **Export…** on its launcher card. On the other computer, install the plugin, click **Import…** and choose the ZIP file. The launcher backs up and replaces files and databases with matching names. It does not merge story databases.

## Privacy

Keep your exported ZIP private. It can contain personal data, original scans and game material. API keys are not transferred. If you choose an external image generation or speech service, the relevant image or text may be sent to that provider.
