import tkinter as tk
from tkinter import filedialog
import shutil
import os
import sys
import gzip
import xml.etree.ElementTree as ET

def copy_samples(als_path, target_path):
    os.makedirs(target_path, exist_ok=True) # skapa mapp om den inte redan finns

    with gzip.open(als_path, 'rb') as f:
        file_content = f.read()

    # hitta samples i sökvägen
    root = ET.fromstring(file_content)

    # skriv ableton version
    version = root.get('Creator')
    print(version)

    device_types = ['OriginalSimpler', 'MultiSampler', 'AudioClip']
    for device_type in device_types:
        for device in root.iter(device_type):
            for sample in device.iter('SampleRef'):
                file_ref = sample.find('FileRef')
                path = file_ref.find('Path')
                value = path.get('Value')
                if os.path.exists(value):
                    shutil.copy(value, target_path) # kopiera filer till specifierad mapp
                else:
                    print('File missing: ', value)

# als_path = sys.argv[1] # hitta sökväg för ableton projekt
# target_path = sys.argv[2] # målmappen för att kopiera
# copy_samples(als_path, target_path)

window = tk.Tk()
window.title('abl-stash oliver2026')

project_path = tk.StringVar()
target_path = tk.StringVar()
status = tk.StringVar()

def choose_project():
    path = filedialog.askopenfilename(filetypes=[('Ableton Live Set', '*.als')])
    project_path.set(path)

def choose_target():
    path = filedialog.askdirectory()
    target_path.set(path)

def copy_files():
    status.set('copying files...')
    window.update()
    copy_samples(project_path.get(), target_path.get())
    status.set('files copied!')

button = tk.Button(window, text='choose project', command=choose_project).pack()
tk.Label(window, textvariable=project_path).pack() # visar projekt path

tk.Button(window, text='choose target', command=choose_target).pack()
tk.Label(window, textvariable=target_path).pack() # visar target path

tk.Button(window, text='copy files', command=copy_files).pack()
tk.Label(window, textvariable=status).pack()

window.mainloop()