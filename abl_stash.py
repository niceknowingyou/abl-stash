import sys
import gzip
import xml.etree.ElementTree as ET

als_path = sys.argv[1] # hitta sökväg för ableton projekt
with gzip.open(als_path, 'rb') as f:
    file_content = f.read()
    
root = ET.fromstring(file_content)
version = root.get('Creator')
print(version)
for sample in root.iter('SampleRef'):
    file_ref = sample.find('FileRef')
    path = file_ref.find('Path')
    print(path.get('Value'))