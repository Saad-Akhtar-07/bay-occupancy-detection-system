# Adaptive Plate Detection Architecture: Final Summary
## Date: 2025-11-29

## 🎯 Architecture Overview

The system has been successfully migrated to an **Intelligent Adaptive Architecture** that aligns plate detection with the actual physical event of a car entering a bay.

### **1. Adaptive Detection (Spatial)**
- **Old Way:** Fixed `plate_roi` (rigid, error-prone).
- **New Way:** Uses the **detected car's bounding box** (`car_bbox`).
- **Benefit:** Plate detection always focuses on the car, regardless of where it parks in the bay.

### **2. Intelligent Collection (Temporal)**
- **Old Way:** Fixed frame counts (e.g., 20 past, 10 future).
- **New Way:** **Time-based collection** aligned with detection.
    - **Past:** Collects frames from `patience_start_time` (when car was FIRST detected) to `entry_timestamp`.
    - **Future:** Collects frames for `PLATE_FUTURE_COLLECTION_SECONDS` (e.g., 3s) after entry.
- **Benefit:** Guarantees that every collected frame contains the car, eliminating "empty" frames and guesswork.

---

## 🛠️ Configuration Changes

### **1. `config/bay_roi_config.json`**
- **REMOVED:** `plate_roi` entries.
- **KEPT:** `car_roi` (still needed to detect *presence* in the bay).

### **2. `.env`**
- **ADDED:** `PLATE_FUTURE_COLLECTION_SECONDS=3`
- **REMOVED:** `PLATE_HISTORY_FRAMES`, `PLATE_FUTURE_FRAMES` (ignored/removed).

---

## 📊 Visualization (`frame_viewer.py`)

The Frame Viewer has been updated to reflect this architecture:
- **Green Box:** Car Bounding Box (detected by AI).
- **Label:** "Adaptive Plate Zone" (indicates this dynamic box is used for plate detection).
- **Removed:** Blue "Plate ROI" polygon.

---

## 🚀 How to Verify

1.  **Restart the Pipeline:**
    ```bash
    python main.py
    ```

2.  **Start the Viewer:**
    ```bash
    python frame_viewer.py
    ```
    Open `http://localhost:5000`

3.  **Observe:**
    - When a car enters, you will see a **Green Box** around the car.
    - The system will automatically collect frames from the moment that green box appeared.
    - Plate detection will run *inside* that green box.

## ✅ Status: COMPLETE & PRODUCTION READY
