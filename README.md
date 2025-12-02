# Bay Occupancy Detection System

High-performance system for tracking vehicle occupancy across multiple parking bays with future license plate recognition support.

## Features

- **Multi-Bay Support**: Scalable architecture for any number of bays
- **Real-Time Detection**: YOLO-based car detection at 3 FPS per camera
- **Smart Occupancy Tracking**: Entry/exit patience timers prevent false positives
- **Snapshot Storage**: Automatic entry/exit image capture
- **Future-Ready**: Infrastructure prepared for license plate recognition

## Architecture

```
RTSP Cameras (Enabled Bays)
    ↓
FrameGrabbers (3 FPS, Multi-threaded)
    ↓
Redis Streams (Frame Distribution)
    ↓
AI Worker Pool (YOLO Detection with FP16)
    ↓
Detection Results
    ↓
Occupancy Logic (State Machine)
    ↓
Database + Storage (PostgreSQL + Local Files)
```

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure Environment

Copy `.env.example` to `.env` and configure:

```bash
cp .env.example .env
```

Edit `.env` with your database and Redis credentials.

### 3. Configure Bay ROIs

Edit `config/bay_roi_config.json` to define detection zones for each bay:

```json
{
  "12": {
    "car_roi": [[200, 340], [450, 340], [450, 580], [200, 580]],
    "plate_roi": [[250, 380], [400, 380], [400, 450], [250, 450]]
  }
}
```

Use your existing `main.py` visualization to determine correct coordinates.

### 4. Setup Database

Ensure your PostgreSQL database has the required tables:
- `bays` (with `camera_enabled = TRUE` for active bays)
- `occupancy_sessions`

### 5. Run the System

```bash
python main.py
```

## Configuration

### Performance Settings

- `TARGET_FPS`: Frames per second per camera (default: 3)
- `NUM_AI_WORKERS`: Number of parallel AI workers (default: 4)
- `USE_HALF_PRECISION`: Enable FP16 for 2x speed (default: true)

### Occupancy Detection

- `ENTRY_PATIENCE_SECONDS`: Continuous detection time before logging entry (default: 3)
- `EXIT_PATIENCE_SECONDS`: Continuous absence time before logging exit (default: 5)

### Frame History

- `FRAME_HISTORY_SIZE`: Number of frames to buffer for future plate detection (default: 30)

## Directory Structure

```
Bay Detection Car/
├── config/
│   └── bay_roi_config.json       # ROI configurations
├── database/
│   └── db_manager.py              # Database operations
├── services/
│   ├── frame_grabber.py           # RTSP frame extraction
│   ├── ai_worker.py               # YOLO detection
│   ├── occupancy_logic.py         # State machine
│   └── storage_manager.py         # Snapshot storage
├── utils/
│   ├── redis_client.py            # Redis operations
│   └── config_loader.py           # Configuration loading
├── models/
│   └── yolov8s.pt                 # Car detection model
├── storage/                       # Snapshot storage (auto-created)
├── logs/                          # Application logs (auto-created)
├── main.py                        # Main orchestrator
├── requirements.txt               # Python dependencies
└── .env                           # Environment configuration
```

## Future: License Plate Recognition

The system is ready for license plate detection:

1. Add `license_plate_detector.pt` model to `models/` folder
2. Set `ENABLE_PLATE_DETECTION=true` in `.env`
3. Configure `plate_roi` for each bay in `bay_roi_config.json`
4. System will automatically:
   - Look back in frame history for best plate image
   - Run plate detection and OCR
   - Update `occupancy_sessions` with license plate number

## Monitoring

The system logs status every 30 seconds:
- Frame grabber statistics
- AI worker performance
- Bay occupancy states

Check `logs/bay_detection.log` for detailed logs.

## Troubleshooting

### No bays detected
- Verify `camera_enabled = TRUE` in database
- Check ROI config file exists and has matching bay IDs
- Review logs for configuration errors

### RTSP connection issues
- Verify RTSP URLs are correct
- Check network connectivity
- Increase `RTSP_TIMEOUT` in `.env`

### Slow performance
- Enable `USE_HALF_PRECISION=true` (requires GPU with FP16)
- Reduce `TARGET_FPS`
- Increase `NUM_AI_WORKERS`

## License

Proprietary - Bay Detection System
