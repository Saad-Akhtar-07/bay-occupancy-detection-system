# 🎥 Frame Viewer - ROI Debugging Tool

## ✅ What I've Created for You

A **beautiful, real-time web-based frame viewer** that helps you debug and verify your ROI configurations!

### Features

✨ **Live Video Streams**
- Real-time frames from all enabled bays
- Smooth streaming at ~10 FPS for viewer

🎯 **ROI Visualization**
- **Red Polygon**: Car detection ROI
- **Blue Polygon**: License plate ROI (for future)
- **Green Boxes**: Detected cars with confidence scores

📊 **Real-Time Status**
- Detection status (DETECTED/EMPTY)
- Confidence scores
- Live updates every 500ms

🖥️ **Two View Modes**
- **Grid View**: See all bays at once
- **Fullscreen View**: Focus on one bay

---

## 🚀 How to Use

### Step 1: Start Main System
First, make sure your main detection system is running:
```bash
python main.py
```

### Step 2: Start Frame Viewer
In a **new terminal**, run:
```bash
python frame_viewer.py
```

Or simply **double-click**: `start_frame_viewer.bat`

### Step 3: Open Browser
Navigate to:
```
http://localhost:5000
```

---

## 🎨 What You'll See

### Main Dashboard (Grid View)
- All enabled bays displayed in a responsive grid
- Live video feed for each bay
- ROI information and status
- Click "View Fullscreen" for detailed view

### Fullscreen View
- Large video display
- Real-time detection status
- Confidence scores
- ROI legend
- Live status updates

---

## 🔧 Debugging ROIs

### Verify Car ROI
1. Watch the **red polygon** on the video
2. Check if it covers the parking spot correctly
3. Ensure cars entering the bay trigger detection

### Verify Plate ROI (Future)
1. Watch the **blue polygon** on the video
2. Check if it covers the license plate area
3. Adjust coordinates if needed

### Adjust ROIs
If ROI looks incorrect:

1. **Stop both systems** (Ctrl+C on both terminals)

2. **Edit ROI config**:
   ```
   config/bay_roi_config.json
   ```

3. **Test with static image** (optional):
   ```bash
   python visualize_roi.py 12 bay12.jpg
   ```

4. **Restart both systems**:
   ```bash
   # Terminal 1
   python main.py
   
   # Terminal 2
   python frame_viewer.py
   ```

---

## 📁 Files Created

```
Bay Detection Car/
├── frame_viewer.py              ✓ Flask web application
├── start_frame_viewer.bat       ✓ Easy startup script
├── templates/
│   ├── index.html              ✓ Grid view template
│   └── bay_view.html           ✓ Fullscreen view template
└── FRAME_VIEWER.md             ✓ Documentation
```

---

## 🎯 Use Cases

### 1. Initial Setup
- Verify ROI coordinates are correct
- Ensure detection zones cover the right areas
- Test with different camera angles

### 2. Debugging
- Check why detection isn't working
- Verify ROI placement
- Monitor detection confidence

### 3. Fine-Tuning
- Adjust ROI size and position
- Optimize detection accuracy
- Test edge cases

---

## 🌐 API Endpoints

The viewer also provides REST API endpoints:

- `GET /api/bays` - List all bay configurations
- `GET /api/bay/<bay_id>/status` - Get detection status for a bay

Example:
```bash
curl http://localhost:5000/api/bay/1/status
```

Response:
```json
{
  "bay_id": 1,
  "detected": true,
  "confidence": 0.87,
  "timestamp": 1732654567.89
}
```

---

## 🎨 UI Features

### Beautiful Design
- Gradient backgrounds
- Smooth animations
- Responsive layout
- Dark theme for fullscreen view

### Color Legend
- 🔴 **Red**: Car Detection ROI
- 🔵 **Blue**: Plate Detection ROI (Future)
- 🟢 **Green**: Detected Car

### Status Indicators
- 🟢 **Live**: Stream is active
- ✅ **Detected**: Car present
- ⚫ **Empty**: No car detected

---

## ⚡ Performance

- **Viewer FPS**: ~10 FPS (optimized for web)
- **Detection FPS**: 3 FPS (as configured)
- **Update Rate**: 500ms for status
- **Latency**: <1 second

---

## 🐛 Troubleshooting

### No Video Showing
**Problem**: Blank video feed

**Solutions**:
1. Ensure `main.py` is running
2. Check Redis is accessible
3. Verify bay is enabled in database
4. Check browser console for errors

### ROI Not Visible
**Problem**: No red/blue polygons

**Solutions**:
1. Verify `config/bay_roi_config.json` has correct bay_id
2. Check ROI coordinates are within frame dimensions
3. Ensure bay_id matches database

### Detection Not Working
**Problem**: No green boxes appearing

**Solutions**:
1. Check AI workers are running (see main.py logs)
2. Verify YOLO model is loaded
3. Ensure ROI covers area where car is present
4. Check detection confidence threshold

### Port Already in Use
**Problem**: "Address already in use" error

**Solutions**:
1. Stop other Flask apps on port 5000
2. Change port in `frame_viewer.py`:
   ```python
   app.run(host='0.0.0.0', port=5001)  # Use 5001 instead
   ```

---

## 💡 Tips

1. **Use Grid View** for monitoring multiple bays
2. **Use Fullscreen View** for detailed debugging
3. **Test with static images** first using `visualize_roi.py`
4. **Adjust ROI iteratively** - small changes, test, repeat
5. **Monitor confidence scores** - should be >0.5 for good detections

---

## 🎬 Next Steps

1. ✅ Start main system
2. ✅ Start frame viewer
3. ✅ Open browser to http://localhost:5000
4. ✅ Verify ROIs are correct
5. ✅ Adjust if needed
6. ✅ Test with real vehicles
7. ✅ Fine-tune patience timers if needed

---

## 🔮 Future Enhancements

When you add license plate detection:
- Blue ROI will be used for plate detection
- Plate detection results will be overlaid
- OCR text will be displayed
- Plate confidence scores will show

---

**Enjoy debugging your ROIs! 🚗📹**
