"""
Flask Frame Viewer for Bay Occupancy Detection System

Real-time web viewer to visualize:
- Live frames from each bay
- Car ROI (red polygon)
- Detection results (bounding boxes)
- Bay occupancy status

This helps debug and verify ROI configurations during testing.

Usage:
    python frame_viewer.py
    
Then open browser: http://localhost:5000
"""

from flask import Flask, render_template, Response, jsonify
import cv2
import numpy as np
import json
import time
import logging
from dotenv import load_dotenv
from utils.redis_client import RedisClient
from utils.config_loader import load_bay_configs
from database.db_manager import DatabaseManager

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Debug flag: set to True to draw bottom-center dot on detected cars
DEBUG_DOT = True

app = Flask(__name__)

# Global instances
redis_client = None
bay_configs = []
db_manager = None


def initialize():
    """Initialize database and Redis connections."""
    global redis_client, bay_configs, db_manager
    
    try:
        logger.info("Initializing Frame Viewer...")
        
        # Initialize database
        db_manager = DatabaseManager()
        
        # Initialize Redis
        redis_client = RedisClient()
        
        # Load bay configurations
        bay_configs = load_bay_configs(db_manager)
        
        logger.info(f"Frame Viewer initialized with {len(bay_configs)} bays")
        return True
        
    except Exception as e:
        logger.error(f"Initialization failed: {e}")
        return False


def draw_roi_on_frame(frame, bay_config, detection_result=None):
    """
    Draw ROIs and detection results on frame.
    
    Args:
        frame (np.ndarray): Original frame
        bay_config (dict): Bay configuration with ROIs
        detection_result (dict, optional): Detection result from AI worker
    
    Returns:
        np.ndarray: Annotated frame
    """
    annotated = frame.copy()
    
    # Draw Car ROI (Red) with coordinate points
    car_roi = bay_config['car_roi']
    cv2.polylines(annotated, [car_roi], isClosed=True, color=(0, 0, 255), thickness=3)
    
    # Add label for car ROI
    cv2.putText(
        annotated, 
        "Car ROI", 
        (car_roi[0][0], car_roi[0][1] - 10),
        cv2.FONT_HERSHEY_SIMPLEX, 
        0.6, 
        (0, 0, 255), 
        2
    )
    
    # Draw coordinate points for Car ROI
    for i, point in enumerate(car_roi):
        x, y = point[0], point[1]
        # Draw circle at each point
        cv2.circle(annotated, (x, y), 8, (0, 255, 255), -1)  # Yellow filled circle
        cv2.circle(annotated, (x, y), 8, (0, 0, 255), 2)     # Red border
        
        # Draw point number and coordinates
        label = f"P{i+1}: ({x},{y})"
        # Background for text
        (text_width, text_height), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 2)
        cv2.rectangle(annotated, (x + 12, y - text_height - 5), (x + 12 + text_width, y + 5), (0, 0, 0), -1)
        # Text
        cv2.putText(
            annotated,
            label,
            (x + 15, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (0, 255, 255),
            2
        )
    
    # Draw Plate ROI (Blue) - REMOVED (Adaptive Architecture)
    # System now uses car bounding box for plate detection
    
    # Draw detection bounding box if present
    if detection_result and detection_result.get('detected'):
        bbox = detection_result.get('bbox')
        if bbox:
            x1, y1, x2, y2 = map(int, bbox)
            
            # Draw Car Bounding Box (Green)
            cv2.rectangle(annotated, (x1, y1), (x2, y2), (0, 255, 0), 2)
            
            # Draw confidence
            confidence = detection_result.get('confidence', 0)
            cv2.putText(
                annotated,
                f"Car: {confidence:.2f}",
                (x1, y1 - 10),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 0),
                2
            )
            
            # Draw "Adaptive Plate Zone" label on the car bbox
            # This indicates where plate detection will happen
            cv2.putText(
                annotated,
                "Adaptive Plate Zone",
                (x1, y2 + 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (0, 255, 255), # Yellow
                1
            )

            # Draw bottom center point for ROI verification (debug)
            if DEBUG_DOT:
                center_x = int((x1 + x2) / 2)
                bottom_y = int(y2)
                # Draw a distinct dot (Magenta) at the bottom center
                cv2.circle(annotated, (center_x, bottom_y), 6, (255, 0, 255), -1)
                # Add a small text label
                cv2.putText(annotated, "Center", (center_x - 20, bottom_y + 20), 
                           cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 255), 1)
    
    # Draw bay info
    bay_id = bay_config['bay_id']
    bay_name = bay_config['bay_name']
    
    # Background for text
    cv2.rectangle(annotated, (10, 10), (400, 80), (0, 0, 0), -1)
    
    # Bay info
    cv2.putText(
        annotated,
        f"Bay {bay_id}: {bay_name}",
        (20, 35),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        (255, 255, 255),
        2
    )
    
    # Detection status
    if detection_result:
        status = "DETECTED" if detection_result.get('detected') else "EMPTY"
        color = (0, 255, 0) if detection_result.get('detected') else (0, 0, 255)
        
        cv2.putText(
            annotated,
            f"Status: {status}",
            (20, 65),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            color,
            2
        )
    
    return annotated


def generate_frames(bay_id):
    """
    Generator function for streaming frames.
    - Shows the EXACT frame that was processed by AI worker
    - Falls back to history if no detection data yet
    
    Args:
        bay_id (int): Bay identifier
    
    Yields:
        bytes: JPEG encoded frame
    """
    # Find bay config
    bay_config = None
    for config in bay_configs:
        if config['bay_id'] == bay_id:
            bay_config = config
            break
    
    if not bay_config:
        logger.error(f"Bay {bay_id} not found in configurations")
        return
    
    logger.info(f"Starting frame stream for Bay {bay_id}")
    
    while True:
        try:
            # Strategy: Get frame from detection stream (synchronized with AI processing)
            detection_stream = f"bay:{bay_id}:detections"
            
            frame = None
            detection_result = None
            
            try:
                # Get latest detection (includes the processed frame)
                messages = redis_client.client.xrevrange(
                    detection_stream,
                    count=1
                )
                
                if messages:
                    message_id, data = messages[0]
                    
                    # Extract detection result
                    detection_result = {
                        'detected': data[b'detected'].decode() == 'True',
                        'confidence': float(data[b'confidence'].decode()),
                        'bbox': json.loads(data[b'bbox'].decode()) if b'bbox' in data else None
                    }
                    
                    # Extract the synchronized frame (if available)
                    if b'frame' in data:
                        frame_bytes = data[b'frame']
                        # Decode JPEG frame
                        nparr = np.frombuffer(frame_bytes, np.uint8)
                        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                        logger.debug(f"Bay {bay_id}: Using synchronized frame from detection stream")
                    
            except Exception as e:
                logger.debug(f"No detection results yet for bay {bay_id}: {e}")
            
            # Fallback: If no frame from detection stream, use history
            if frame is None:
                history_frames = redis_client.get_history_frames(bay_id, count=1)
                if history_frames:
                    # Unpack tuple: (frame, timestamp, metadata)
                    frame = history_frames[-1][0]
                    logger.debug(f"Bay {bay_id}: Fallback to history frame")
            
            # If we have a frame, annotate and send it
            if frame is not None:
                # Draw ROIs and annotations
                annotated_frame = draw_roi_on_frame(frame, bay_config, detection_result)
                
                # Encode frame as JPEG
                ret, buffer = cv2.imencode('.jpg', annotated_frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                
                if ret:
                    frame_bytes = buffer.tobytes()
                    
                    # Yield frame in multipart format
                    yield (b'--frame\r\n'
                           b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
            
            # Small delay to control frame rate (10 FPS for viewer)
            time.sleep(0.1)
            
        except Exception as e:
            logger.error(f"Error generating frame for bay {bay_id}: {e}")
            time.sleep(1)


@app.route('/')
def index():
    """Main page showing all bays."""
    return render_template('index.html', bays=bay_configs)


@app.route('/bay/<int:bay_id>')
def bay_view(bay_id):
    """Single bay view."""
    bay_config = None
    for config in bay_configs:
        if config['bay_id'] == bay_id:
            bay_config = config
            break
    
    if not bay_config:
        return "Bay not found", 404
    
    return render_template('bay_view.html', bay=bay_config)


@app.route('/video_feed/<int:bay_id>')
def video_feed(bay_id):
    """Video streaming route."""
    return Response(
        generate_frames(bay_id),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


@app.route('/api/bays')
def api_bays():
    """API endpoint to get all bay configurations."""
    bays_info = []
    for config in bay_configs:
        bays_info.append({
            'bay_id': config['bay_id'],
            'bay_name': config['bay_name'],
            'car_roi': config['car_roi'].tolist()
            # plate_roi removed
        })
    return jsonify(bays_info)


@app.route('/api/bay/<int:bay_id>/status')
def api_bay_status(bay_id):
    """API endpoint to get bay status."""
    try:
        # Get latest detection
        detection_stream = f"bay:{bay_id}:detections"
        messages = redis_client.client.xrevrange(detection_stream, count=1)
        
        if messages:
            message_id, data = messages[0]
            return jsonify({
                'bay_id': bay_id,
                'detected': data[b'detected'].decode() == 'True',
                'confidence': float(data[b'confidence'].decode()),
                'timestamp': float(data[b'timestamp'].decode())
            })
        else:
            return jsonify({
                'bay_id': bay_id,
                'detected': False,
                'confidence': 0.0,
                'timestamp': 0
            })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


if __name__ == '__main__':
    if initialize():
        logger.info("=" * 80)
        logger.info("Frame Viewer Starting")
        logger.info("=" * 80)
        logger.info("Open your browser and navigate to: http://localhost:5000")
        logger.info("=" * 80)
        
        app.run(host='0.0.0.0', port=5000, debug=False, threaded=True)
    else:
        logger.error("Failed to initialize Frame Viewer")
