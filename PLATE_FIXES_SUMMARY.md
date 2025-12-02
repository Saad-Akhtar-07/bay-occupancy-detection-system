# Plate Detection Fixes - Summary

## Issues Fixed

### Issue 1: Failed OCR Logging Not Visible ❌ → ✅
**Problem**: OCR failures were logged at DEBUG level (line 903), invisible with LOG_LEVEL=INFO  
**Fix**: Changed to WARNING level so you can see when/why OCR fails:
```python
logger.warning(f"Worker {self.worker_id}: Frame {frame_idx} - "
              f"Plate detected (conf: {detection_conf:.2f}) but OCR failed (text: {text}, len: {len(text) if text else 0})")
```

### Issue 2: Failed OCR Snapshots Not Helpful ❌ → ✅
**Problem**: Only saving one version of failed plates made debugging difficult  
**Fix**: Now saves BOTH versions for comparison:
- `session_X_FAILED_OCR_original_frameY_timestamp.jpg` - Raw plate crop from YOLO
- `session_X_FAILED_OCR_preprocessed_frameY_timestamp.jpg` - After preprocessing pipeline

This lets you see:
- If the original crop is good quality
- If preprocessing is helping or hurting
- What the OCR engine actually sees

### Issue 3: Time-Window Collection Status ✅
**Confirmed Working**: The time-based collection is correctly implemented:
- Entry: From `patience_start_time` + `PLATE_FUTURE_COLLECTION_SECONDS` (3s)
- Exit: Lookback `PLATE_EXIT_LOOKBACK_FRAMES` (50) and analyze last `PLATE_EXIT_ANALYSIS_FRAMES` (20)

## What You'll See Now

### In Logs:
```
Worker 0: Frame 6 - Car crop: (203, 232, 3), bbox: [380,137,526,264]
Worker 0: Frame 6 - YOLO detected 1 plate(s)
Worker 0: Frame 6 - Best plate detection confidence: 0.774
Worker 0: Frame 6 - Plate crop: (39, 50, 3), bbox in car: [135,119,158,137]
Worker 0: Frame 6 - Plate detected (conf: 0.77) but OCR failed (text: None, len: 0)
Worker 0: Saving 1 failed OCR plates for debugging
```

### In Storage Folder (`storage/plates/`):
For each failed OCR, you'll get TWO images:
1. **Original**: `session_28_FAILED_OCR_original_frame6_1733041596558.jpg`
2. **Preprocessed**: `session_28_FAILED_OCR_preprocessed_frame6_1733041596558.jpg`

## Debugging Workflow

1. **Check logs** for "OCR failed" warnings
2. **Open both snapshot files** side-by-side
3. **Compare**:
   - Is original plate visible? → Good YOLO detection
   - Is preprocessed better/worse? → Adjust preprocessing settings
   - Can YOU read the text? → If not, OCR won't either
4. **Adjust settings** in `.env`:
   - `PLATE_CROP_EXPANSION` - More context around plate
   - `PLATE_UPSCALE_TARGET_HEIGHT` - Larger for OCR
   - `ENABLE_PERSPECTIVE_CORRECTION` - For angled cameras
   - `ENABLE_BLUR_REDUCTION` - For motion blur

## Common Issues & Solutions

| Symptom | Original Plate | Preprocessed | Solution |
|---------|---------------|--------------|----------|
| Plate too small | Tiny (< 30px) | Better but still small | Increase `PLATE_UPSCALE_TARGET_HEIGHT` |
| Plate cut off | Edges missing | Edges missing | Increase `PLATE_CROP_EXPANSION` |
| Plate blurry | Readable | Too processed | Disable `ENABLE_BLUR_REDUCTION` |
| Plate angled | Skewed | Skewed | Enable `ENABLE_PERSPECTIVE_CORRECTION` |
| Can't read either | Unreadable | Unreadable | Camera quality issue, adjust positioning |

## Next Steps

1. Run the system again
2. Check for new failed OCR snapshots in `storage/plates/`
3. Compare original vs preprocessed
4. Adjust settings based on what you see
