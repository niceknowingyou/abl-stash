abl-stash collects the drum sounds and one-shots used in an Ableton Live set and copies them to a folder you choose.

Drag one or more .als files into the window, or click "Välj projekt…" to pick them. The program lists every sample it finds, with its type, track and file path. Samples that can't be found on disk are shown in red. Choose a destination folder and click "Kopiera".

By default it takes samples from Drum Racks and from Simpler and Sampler. You can also tick audio clips ("Ljudklipp") and other samples ("Övrigt"), such as reverb impulse responses. A pad counts as used if a sample is loaded on it, even if no MIDI note plays it.

If the path saved in the set is wrong, for example because the set was made on another computer, the program looks for the file in the project folder, the User Library and your Packs. Files already in the destination folder are skipped. If two different files have the same name, the second one gets a number, like "Kick (2).wav".

To run it you need Python 3. Double-click abl-stash.bat, or drop .als files onto it. You can also run "python abl_stash.py". Drag and drop needs one extra package:

    pip install -r requirements.txt

Without that package, use the button to pick projects.
