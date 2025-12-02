"""
Test Tesseract OCR on the ABY 698 plate
Tesseract is often better than EasyOCR for degraded/small text
"""
import cv2
import numpy as np

try:
    import pytesseract
    # If Tesseract is not in PATH, uncomment and set the path:
    pytesseract.pytesseract.tesseract_cmd = r'C:\Users\Muhammad Saad Akhtar\AppData\Local\Programs\Tesseract-OCR\tesseract.exe'
except ImportError:
    print("ERROR: pytesseract not installed!")
    print("Install with: pip install pytesseract")
    print("Also install Tesseract: https://github.com/UB-Mannheim/tesseract/wiki")
    exit(1)

print("="*60)
print("TESSERACT OCR TEST FOR ABY 698")
print("="*60)

# Load original
original = cv2.imread('test_output/car_0_2_preprocessed.jpg')
print(f"\nOriginal size: {original.shape[1]}x{original.shape[0]} pixels")

# Upscale aggressively
SCALE = 6
h, w = original.shape[:2]
upscaled = cv2.resize(original, (w*SCALE, h*SCALE), interpolation=cv2.INTER_LANCZOS4)
print(f"Upscaled to: {upscaled.shape[1]}x{upscaled.shape[0]} pixels")

# PASS 1: Direct on upscaled color
print(f"\n{'='*60}")
print("PASS 1: Upscaled Color Image")
print("="*60)
config = '--psm 7 --oem 3 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
text = pytesseract.image_to_string(upscaled, config=config).strip()
print(f"Detected: '{text}'")

# PASS 2: Grayscale + CLAHE
print(f"\n{'='*60}")
print("PASS 2: Grayscale + Gentle CLAHE")
print("="*60)
gray = cv2.cvtColor(upscaled, cv2.COLOR_BGR2GRAY)
clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
enhanced = clahe.apply(gray)
text = pytesseract.image_to_string(enhanced, config=config).strip()
print(f"Detected: '{text}'")

# PASS 3: Binary threshold
print(f"\n{'='*60}")
print("PASS 3: Otsu Thresholding")
print("="*60)
_, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
text = pytesseract.image_to_string(thresh, config=config).strip()
print(f"Detected: '{text}'")

# PASS 4: Inverted
print(f"\n{'='*60}")
print("PASS 4: Inverted Threshold")
print("="*60)
_, thresh_inv = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
text = pytesseract.image_to_string(thresh_inv, config=config).strip()
print(f"Detected: '{text}'")

# PASS 5: High contrast
print(f"\n{'='*60}")
print("PASS 5: High Contrast CLAHE")
print("="*60)
clahe_strong = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
high_contrast = clahe_strong.apply(gray)
text = pytesseract.image_to_string(high_contrast, config=config).strip()
print(f"Detected: '{text}'")

# PASS 6: With padding
print(f"\n{'='*60}")
print("PASS 6: CLAHE + White Padding")
print("="*60)
padded = cv2.copyMakeBorder(enhanced, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
text = pytesseract.image_to_string(padded, config=config).strip()
print(f"Detected: '{text}'")

# PASS 7: PSM 8 (single word mode)
print(f"\n{'='*60}")
print("PASS 7: Single Word Mode (PSM 8)")
print("="*60)
config_word = '--psm 8 --oem 3 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
text = pytesseract.image_to_string(enhanced, config=config_word).strip()
print(f"Detected: '{text}'")

# PASS 8: PSM 13 (raw line mode)
print(f"\n{'='*60}")
print("PASS 8: Raw Line Mode (PSM 13)")
print("="*60)
config_raw = '--psm 13 --oem 3 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
text = pytesseract.image_to_string(enhanced, config=config_raw).strip()
print(f"Detected: '{text}'")

print(f"\n{'='*60}")
print("TESSERACT TEST COMPLETE")
print("="*60)
print("\nExpected: 'ABY 698' or 'ABY698'")
print("\nIf Tesseract also fails, the plate crop quality is too poor.")
print("Consider using a specialized ALPR system or better cameras.")
