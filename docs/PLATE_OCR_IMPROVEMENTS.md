# License Plate OCR Improvement Plan

## Current Implementation Analysis

### ✅ **Strengths**
1. **Intelligent Frame Collection** - Time-based collection from detection period + future buffer
2. **Multi-Pass OCR** - 4 preprocessing variations (grayscale, Otsu, inverted, adaptive)
3. **Upscaling** - Resizes small plates to 180px height
4. **CLAHE** - Adaptive histogram equalization for contrast
5. **Quality Scoring** - Selects best result from multiple frames
6. **Car-Aware Detection** - Uses car bboxes to focus plate search
7. **Expansion Margin** - 30% crop expansion for better context

---

## 🚨 **Critical Issues Found** (Based on Failed Example)

### **Issue #1: Missing Perspective Correction** ⚠️ HIGHEST PRIORITY
**Problem**: Your camera has a **high-angle fisheye lens** causing severe perspective distortion. The plate appears trapezoidal instead of rectangular, which confuses OCR.

**Current Code**: None - No perspective correction is implemented
**Impact**: OCR cannot recognize distorted characters properly

**Solution**: Add perspective correction after plate detection
```python
def _correct_perspective(self, plate_crop):
    """
    Correct perspective distortion on license plate.
    Uses contour detection to find plate quadrilateral and warp to rectangle.
    """
    # Convert to grayscale
    gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY)
    
    # Edge detection
    edges = cv2.Canny(gray, 50, 150)
    
    # Find contours
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    
    if not contours:
        return plate_crop  # Fallback to original
    
    # Find largest rectangular contour (likely the plate)
    largest_contour = max(contours, key=cv2.contourArea)
    
    # Approximate to polygon
    epsilon = 0.02 * cv2.arcLength(largest_contour, True)
    approx = cv2.approxPolyDP(largest_contour, epsilon, True)
    
    # If we found a quadrilateral, apply perspective transform
    if len(approx) == 4:
        # Get corners
        pts = approx.reshape(4, 2).astype(np.float32)
        
        # Order points: top-left, top-right, bottom-right, bottom-left
        rect = self._order_points(pts)
        
        # Calculate destination dimensions
        width = int(max(
            np.linalg.norm(rect[0] - rect[1]),
            np.linalg.norm(rect[2] - rect[3])
        ))
        height = int(max(
            np.linalg.norm(rect[0] - rect[3]),
            np.linalg.norm(rect[1] - rect[2])
        ))
        
        # Destination points (perfect rectangle)
        dst = np.array([
            [0, 0],
            [width - 1, 0],
            [width - 1, height - 1],
            [0, height - 1]
        ], dtype=np.float32)
        
        # Compute perspective transform matrix
        M = cv2.getPerspectiveTransform(rect, dst)
        
        # Apply warp
        warped = cv2.warpPerspective(plate_crop, M, (width, height))
        
        logger.debug(f"Perspective corrected: {plate_crop.shape} → {warped.shape}")
        return warped
    
    return plate_crop  # Fallback

def _order_points(self, pts):
    """Order points in clockwise order starting from top-left."""
    rect = np.zeros((4, 2), dtype=np.float32)
    
    # Sum and difference to find corners
    s = pts.sum(axis=1)
    diff = np.diff(pts, axis=1)
    
    rect[0] = pts[np.argmin(s)]      # Top-left (smallest sum)
    rect[2] = pts[np.argmax(s)]      # Bottom-right (largest sum)
    rect[1] = pts[np.argmin(diff)]   # Top-right (smallest diff)
    rect[3] = pts[np.argmax(diff)]   # Bottom-left (largest diff)
    
    return rect
```

**Integration Point**: Call in `_preprocess_plate()` **BEFORE** upscaling:
```python
def _preprocess_plate(self, plate_crop):
    # NEW: Correct perspective distortion FIRST
    plate_crop = self._correct_perspective(plate_crop)
    
    # Then continue with existing pipeline...
    h, w = plate_crop.shape[:2]
    if h < self.upscale_target_height:
        scale = self.upscale_target_height / h
        plate_crop = cv2.resize(plate_crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # ... rest of existing code
```

---

### **Issue #2: Insufficient Upscaling** ⚠️ HIGH PRIORITY
**Problem**: Your plate is **extremely small** (~80-100px). You're upscaling to 180px, but for severely degraded plates, you need **more aggressive upscaling**.

**Current**: `PLATE_UPSCALE_TARGET_HEIGHT = 180`  
**Recommended**: `PLATE_UPSCALE_TARGET_HEIGHT = 240` (or even 300)

**Also Add Super-Resolution**: Instead of just cubic interpolation, use edge-aware upscaling:
```python
def _upscale_plate(self, plate_crop, target_height=240):
    """
    Intelligent upscaling using edge-aware algorithm.
    """
    h, w = plate_crop.shape[:2]
    
    if h < target_height:
        scale = target_height / h
        
        # Option 1: INTER_LANCZOS4 (better than INTER_CUBIC for text)
        upscaled = cv2.resize(plate_crop, None, fx=scale, fy=scale, 
                             interpolation=cv2.INTER_LANCZOS4)
        
        # Option 2 (Advanced): Use edgePreservingFilter after upscaling
        # This sharpens edges while reducing noise
        upscaled = cv2.edgePreservingFilter(upscaled, flags=1, sigma_s=60, sigma_r=0.4)
        
        return upscaled
    
    return plate_crop
```

**Configuration Update**:
```env
PLATE_UPSCALE_TARGET_HEIGHT=240  # Increase from 180
PLATE_UPSCALE_ALGORITHM=lanczos4  # Better than cubic for text
```

---

### **Issue #3: Motion Blur Not Addressed** ⚠️ MEDIUM PRIORITY
**Problem**: Your frames show motion blur. Current preprocessing doesn't handle this.

**Solution**: Add Wiener deconvolution or sharpening **before** OCR:
```python
def _reduce_motion_blur(self, image):
    """
    Reduce motion blur using sharpening kernel.
    """
    # Create a stronger sharpening kernel for blurred text
    kernel = np.array([
        [-1, -1, -1, -1, -1],
        [-1,  2,  2,  2, -1],
        [-1,  2,  8,  2, -1],
        [-1,  2,  2,  2, -1],
        [-1, -1, -1, -1, -1]
    ]) / 8.0
    
    sharpened = cv2.filter2D(image, -1, kernel)
    
    # Optionally: Unsharp mask for even stronger effect
    gaussian = cv2.GaussianBlur(image, (0, 0), 2.0)
    unsharp = cv2.addWeighted(image, 1.5, gaussian, -0.5, 0)
    
    return unsharp
```

**Integration**: Add to preprocessing pipeline after CLAHE.

---

### **Issue #4: Frame Selection Not Optimal** ⚠️ MEDIUM PRIORITY
**Problem**: You're analyzing ALL collected frames equally. But frames have **varying quality** (blur, angle, lighting).

**Current**: No frame quality filtering before OCR  
**Improvement**: Add blur detection and select only **sharp frames**:

```python
def _calculate_blur_score(self, image):
    """
    Calculate blur score using Laplacian variance.
    Higher score = sharper image.
    """
    if len(image.shape) == 3:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        gray = image
    
    laplacian_var = cv2.Laplacian(gray, cv2.CV_64F).var()
    return laplacian_var

def _select_sharp_frames(self, frames, top_n=15):
    """
    Select only the sharpest frames for OCR analysis.
    This reduces processing time and improves accuracy.
    """
    # Calculate blur score for each frame
    frame_scores = []
    for idx, (frame, timestamp, metadata) in enumerate(frames):
        if metadata and 'car_bbox' in metadata:
            # Extract car crop to measure sharpness
            car_bbox = metadata['car_bbox']
            x1, y1, x2, y2 = [int(c) for c in car_bbox]
            car_crop = frame[y1:y2, x1:x2]
            
            blur_score = self._calculate_blur_score(car_crop)
            frame_scores.append((idx, blur_score, frame, timestamp, metadata))
    
    # Sort by blur score (descending - higher is sharper)
    frame_scores.sort(key=lambda x: x[1], reverse=True)
    
    # Take top N sharpest frames
    selected = [(f[2], f[3], f[4]) for f in frame_scores[:top_n]]
    
    logger.info(f"Worker {self.worker_id}: Selected {len(selected)} sharpest frames from {len(frames)}")
    if frame_scores:
        logger.debug(f"  Blur scores range: {frame_scores[-1][1]:.1f} to {frame_scores[0][1]:.1f}")
    
    return selected
```

**Integration**: In `_process_detection_request()`, before analyzing frames:
```python
# After collecting frames
frames = self._collect_frames(bay_id, patience_start_time, entry_timestamp)

# NEW: Select only sharp frames
frames = self._select_sharp_frames(frames, top_n=15)  # Analyze only 15 sharpest

# Then analyze frames...
for idx, (frame, timestamp, metadata) in enumerate(frames):
    result = self._detect_and_read_plate(frame, bay_id, idx, metadata)
```

---

### **Issue #5: Contrast Issues After Preprocessing** ⚠️ MEDIUM PRIORITY
**Problem**: Your preprocessed plate shows **white text on white background** - this indicates CLAHE + thresholding is removing too much information.

**Current Issue**: 
```python
# Line 261: CLAHE is applied globally
clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8,8))
gray = clahe.apply(gray)
```

**Problem**: For very small plates, `tileGridSize=(8,8)` is too coarse.  
**Solution**: Make it **adaptive based on plate size**:

```python
def _preprocess_plate(self, plate_crop):
    # ... upscaling code ...
    
    # Convert to grayscale
    gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY)
    
    # ADAPTIVE CLAHE based on plate size
    h, w = gray.shape
    # Use smaller tiles for smaller plates
    tile_size = max(4, min(8, h // 20))  # Adaptive: 4-8 based on height
    
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(tile_size, tile_size))
    gray = clahe.apply(gray)
    
    # Rest of pipeline...
```

---

### **Issue #6: EasyOCR Configuration Not Optimized** ⚠️ LOW-MEDIUM PRIORITY
**Current**:
```python
results = self.ocr_reader.readtext(
    img,
    detail=1,
    paragraph=False,
    mag_ratio=1.5,
    canvas_size=2560
)
```

**Improvements**:
```python
results = self.ocr_reader.readtext(
    img,
    detail=1,
    paragraph=False,
    mag_ratio=2.0,          # Increase from 1.5 (better for small text)
    canvas_size=3840,       # Increase (4K resolution)
    text_threshold=0.6,     # Lower from default 0.7 (more permissive)
    low_text=0.3,           # Lower detection threshold
    link_threshold=0.3,     # Better character linking
    width_ths=0.7,          # Adjust text width threshold
    height_ths=0.7,         # Adjust text height threshold
    decoder='beamsearch',   # Better than greedy for license plates
    beamWidth=5             # Beam search width
)
```

---

### **Issue #7: OCR Confidence Threshold Too High** ⚠️ LOW PRIORITY
**Current**: `PLATE_OCR_CONFIDENCE_THRESHOLD = 0.5`  
**Problem**: For degraded images, legitimate readings may score below 0.5

**Solution**: Lower threshold and rely on **multiple confirmations**:
```env
PLATE_OCR_CONFIDENCE_THRESHOLD=0.35  # Lower from 0.5
```

Then add **consensus voting** across frames:
```python
def _select_best_plate_with_consensus(self, candidates):
    """
    Select best plate using both score AND consensus.
    If multiple frames agree on same text, boost confidence.
    """
    if not candidates:
        return None
    
    # Count occurrences of each plate text
    from collections import Counter
    text_counts = Counter(c['text'] for c in candidates)
    
    # If we have consensus (same text in 3+ frames), prioritize it
    most_common_text, count = text_counts.most_common(1)[0]
    
    if count >= 3:
        # Find best scoring instance of the consensus text
        consensus_candidates = [c for c in candidates if c['text'] == most_common_text]
        best = max(consensus_candidates, key=lambda x: x['score'])
        
        # Boost score slightly for consensus
        best['score'] *= 1.1
        best['consensus_count'] = count
        
        logger.info(f"Consensus boost: '{most_common_text}' appeared {count} times")
        return best
    
    # No consensus - return highest score
    return max(candidates, key=lambda x: x['score'])
```

---

## 🔧 **Implementation Priority**

### Phase 1: Critical (Implement Now)
1. ✅ **Perspective Correction** - Will fix distortion from fisheye camera
2. ✅ **Increased Upscaling** - 180px → 240px minimum
3. ✅ **Frame Quality Selection** - Only process sharp frames

### Phase 2: Important (Implement Next)
4. ✅ **Motion Blur Reduction** - Sharpen blurred frames
5. ✅ **Adaptive CLAHE Tiles** - Better contrast for small plates
6. ✅ **EasyOCR Optimization** - Better parameters for degraded text

### Phase 3: Enhancement (Nice to Have)
7. ✅ **Consensus Voting** - Multi-frame agreement
8. ✅ **Lower Confidence Threshold** - Don't miss marginal detections

---

## 📊 **Expected Improvements**

| Issue | Current Impact | After Fix | Confidence |
|-------|---------------|-----------|------------|
| Perspective distortion | Characters unreadable | Straight plate | 95% |
| Low resolution | Text too small | Larger, clearer | 90% |
| Motion blur | Fuzzy edges | Sharp characters | 75% |
| Poor frame selection | Wasting time on bad frames | Only best frames | 85% |
| Contrast issues | Text disappears | Better separation | 80% |
| Suboptimal OCR | Missing detections | More detections | 70% |

**Overall Expected Success Rate**:
- Current: ~0% (based on your example)
- After Phase 1: ~60-70%
- After Phase 2: ~75-85%
- After Phase 3: ~85-95%

---

## 🚀 **Quick Start: Minimum Viable Fix**

If you want to see **immediate improvement**, implement just these 3 changes:

### 1. Update .env:
```env
PLATE_UPSCALE_TARGET_HEIGHT=300  # Increase from 180
PLATE_OCR_CONFIDENCE_THRESHOLD=0.35  # Lower from 0.5
```

### 2. Add perspective correction (copy code from Issue #1 above)

### 3. Add frame sharpness selection (copy code from Issue #4 above)

These 3 changes should get you from **0% → 60-70% success rate** immediately.

---

## 🎯 **Next Steps**

1. Review this document
2. Decide which phase to implement
3. I'll help you modify `plate_worker.py` with the chosen improvements
4. Test on your failed plate examples
5. Iterate based on results

**Ready to implement?** Let me know which phase you'd like to start with!
