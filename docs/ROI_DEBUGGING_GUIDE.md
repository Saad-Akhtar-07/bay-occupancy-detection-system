# Frame Viewer - Coordinate Display Update

## ✨ What's New

I've enhanced the frame viewer to show **coordinate point numbers and values** directly on the video feed!

### What You'll See Now

#### Car ROI (Red Polygon)
- **Yellow circles** with red borders at each corner point
- **Point labels** showing:
  - `P1: (200, 340)` - Point 1 coordinates
  - `P2: (450, 340)` - Point 2 coordinates
  - `P3: (450, 580)` - Point 3 coordinates
  - `P4: (200, 580)` - Point 4 coordinates

#### Plate ROI (Blue Polygon)
- **Cyan circles** with blue borders at each corner point
- **Smaller point labels** showing coordinates

### How to Use for ROI Debugging

1. **Restart frame viewer**:
   ```bash
   # Stop current viewer (Ctrl+C)
   python frame_viewer.py
   ```

2. **Open browser**: http://localhost:5000

3. **Look at the coordinate labels** on each corner

4. **Adjust coordinates** in `config/bay_roi_config.json`:
   ```json
   "1": {
     "car_roi": [
       [200, 340],  // P1: Top-left
       [450, 340],  // P2: Top-right
       [450, 580],  // P3: Bottom-right
       [200, 580]   // P4: Bottom-left
     ]
   }
   ```

5. **Restart main system** to apply changes:
   ```bash
   python main.py
   ```

### Visual Guide

```
P1 (200,340) ●━━━━━━━━━━━━━━━━━━━━━━━━━━━━● P2 (450,340)
             ┃                              ┃
             ┃        Car ROI Area          ┃
             ┃                              ┃
P4 (200,580) ●━━━━━━━━━━━━━━━━━━━━━━━━━━━━● P3 (450,580)
```

### Tips for Adjusting ROI

- **Move left**: Decrease X values
- **Move right**: Increase X values  
- **Move up**: Decrease Y values
- **Move down**: Increase Y values

Example: To move the entire ROI 50 pixels to the right:
```json
"car_roi": [
  [250, 340],  // was [200, 340]
  [500, 340],  // was [450, 340]
  [500, 580],  // was [450, 580]
  [250, 580]   // was [200, 580]
]
```

Now you can see exactly where each point is and adjust them precisely! 🎯
