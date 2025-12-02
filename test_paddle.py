"""
Correct PaddleOCR test script for new API (2024+)
Works with PaddleOCR Pipelines (new output format)
"""

import cv2
from paddleocr import PaddleOCR

print("="*70)
print("           PADDLEOCR MULTI-TEST FOR LICENSE PLATE (ABY 698)")
print("="*70)

# ---------------------------------------------------------
# LOAD IMAGE
# ---------------------------------------------------------
img_path = "test_output/car_0_2_preprocessed.jpg"

img = cv2.imread(img_path)
if img is None:
    print("ERROR: image not found:", img_path)
    exit()

print(f"\nLoaded: {img_path}")
print(f"Resolution: {img.shape[1]} x {img.shape[0]}\n")

# ---------------------------------------------------------
# OCR FUNCTION FOR NEW API FORMAT
# ---------------------------------------------------------
def run_ocr(title, ocr, img_path):
    print("\n" + "="*70)
    print(title)
    print("="*70)

    result = ocr.predict(img_path)

    if "detected_texts" not in result or len(result["detected_texts"]) == 0:
        print("No text detected.")
        return

    texts = result["detected_texts"]

    print(f"Detected {len(texts)} region(s):")

    for item in texts:
        text = item.get("text", "")
        score = item.get("confidence", 0)
        print(f"   ✓ {text}   | Conf: {score:.3f}")


# ---------------------------------------------------------
# TEST 1: Default OCR
# ---------------------------------------------------------
print("Initializing PaddleOCR...\n")

ocr_default = PaddleOCR(lang="en")
run_ocr("TEST 1: Default OCR", ocr_default, img_path)

# ---------------------------------------------------------
# TEST 2: LOWER THRESHOLDS (NEW PARAM NAMES)
# ---------------------------------------------------------
ocr_low = PaddleOCR(
    lang="en",
    text_det_thresh=0.2,       # NEW NAME
    text_det_box_thresh=0.3    # NEW NAME
)
run_ocr("TEST 2: Low Thresholds", ocr_low, img_path)

# ---------------------------------------------------------
# END
# ---------------------------------------------------------
print("\n" + "="*70)
print("PADDLEOCR TESTS COMPLETE")
print("="*70)
