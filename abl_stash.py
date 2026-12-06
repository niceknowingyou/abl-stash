import sys
import gzip

als_path = sys.argv[1] # hitta sökväg för ableton projekt
with gzip.open(als_path, 'rb') as f:
    file_content = f.read()
print(file_content[:500])
print(len(file_content))