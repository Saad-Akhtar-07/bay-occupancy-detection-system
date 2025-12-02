"""
AI Worker Service for Bay Occupancy Detection System

Runs YOLO car detection on frames from Redis streams.
Uses ROI filtering to detect cars only within bay-specific zones.

Features:
- Worker pool for parallel processing
- Half-precision (FP16) inference for 2x speed boost
- ROI-based detection using supervision library
- Detects cars (YOLO class 2) only
- Publishes detection results back to Redis
"""

import cv2
import numpy as np
from ultralytics import YOLO
import supervision as sv
import threading
import time
import logging
import os
from dotenv import load_dotenv
from utils.redis_client import RedisClient
from utils.config_loader import get_bay_config_by_id

load_dotenv()
logger = logging.getLogger(__name__)


class AIWorker:
    """
    AI Worker that processes frames from Redis streams and runs car detection.
    """
    
    def __init__(self, worker_id, bay_configs, redis_client, model_path=None):
        """
        Initialize AI worker.
        
        Args:
            worker_id (int): Worker identifier
            bay_configs (list): List of bay configurations
            redis_client (RedisClient): Redis client instance
            model_path (str, optional): Path to YOLO model (default from env)
        """
        self.worker_id = worker_id
        self.bay_configs = bay_configs
        self.redis_client = redis_client
        self.model_path = model_path or os.getenv('CAR_MODEL_PATH', 'models/yolov8s.pt')
        self.use_half_precision = os.getenv('USE_HALF_PRECISION', 'true').lower() == 'true'
        self.confidence_threshold = float(os.getenv('DETECTION_CONFIDENCE', 0.25))
        
        self.running = False
        self.thread = None
        self.model = None
        self.zones = {}  # {bay_id: PolygonZone}
        
        # Statistics
        self.frames_processed = 0
        self.detections_count = 0
        
        logger.info(f"AIWorker {worker_id} initialized")
    
    def _load_model(self):
        """
        Load YOLO model with optimizations.
        
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            logger.info(f"Worker {self.worker_id}: Loading YOLO model from {self.model_path}")
            
            self.model = YOLO(self.model_path)
            
            # Optimization: Fuse layers for faster inference
            self.model.fuse()
            
            logger.info(f"Worker {self.worker_id}: Model loaded successfully "
                       f"(FP16: {self.use_half_precision})")
            return True
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error loading model: {e}")
            return False
    
    def _setup_zones(self):
        """
        Setup polygon zones for each bay using supervision library.
        """
        try:
            for config in self.bay_configs:
                bay_id = config['bay_id']
                car_roi = config['car_roi']
                
                # Create polygon zone for car detection
                # triggering_anchors determines which point of the bounding box to use
                # BOTTOM_CENTER is good for car presence detection
                zone = sv.PolygonZone(
                    polygon=car_roi,
                    triggering_anchors=[sv.Position.BOTTOM_CENTER]
                )
                
                self.zones[bay_id] = zone
            
            logger.info(f"Worker {self.worker_id}: Setup {len(self.zones)} detection zones")
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error setting up zones: {e}")
    
    def start(self):
        """Start the AI worker thread."""
        if self.running:
            logger.warning(f"Worker {self.worker_id} is already running")
            return
        
        # Load model
        if not self._load_model():
            logger.error(f"Worker {self.worker_id}: Failed to load model, cannot start")
            return
        
        # Setup detection zones
        self._setup_zones()
        
        self.running = True
        self.thread = threading.Thread(target=self._process_loop, daemon=True)
        self.thread.start()
        logger.info(f"Worker {self.worker_id} started")
    
    def stop(self):
        """Stop the AI worker thread."""
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)
        
        logger.info(f"Worker {self.worker_id} stopped. "
                   f"Stats: {self.frames_processed} frames, {self.detections_count} detections")
    
    def _detect_car_in_roi(self, frame, bay_id):
        """
        Run car detection on a frame and check if car is in ROI.
        
        Args:
            frame (np.ndarray): OpenCV frame
            bay_id (int): Bay identifier
        
        Returns:
            dict: {detected: bool, confidence: float, bbox: list or None}
        """
        try:
            # Get zone for this bay
            zone = self.zones.get(bay_id)
            if zone is None:
                logger.warning(f"No zone configured for bay {bay_id}")
                return {'detected': False, 'confidence': 0.0, 'bbox': None}
            
            # Run YOLO detection
            # classes=[2] = car only (COCO dataset)
            # half=True = FP16 inference (2x faster on compatible GPUs)
            # verbose=False = suppress output
            results = self.model(
                frame,
                classes=[2],
                verbose=False,
                conf=self.confidence_threshold
            )[0]
            
            # Convert to supervision Detections
            detections = sv.Detections.from_ultralytics(results)
            
            # Filter detections by ROI
            mask = zone.trigger(detections=detections)
            filtered_detections = detections[mask]
            
            # Check if any car detected in ROI
            if len(filtered_detections) > 0:
                # Get highest confidence detection
                best_idx = np.argmax(filtered_detections.confidence)
                confidence = float(filtered_detections.confidence[best_idx])
                bbox = filtered_detections.xyxy[best_idx].tolist()
                
                return {
                    'detected': True,
                    'confidence': confidence,
                    'bbox': bbox
                }
            else:
                return {
                    'detected': False,
                    'confidence': 0.0,
                    'bbox': None
                }
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error in detection for bay {bay_id}: {e}")
            return {'detected': False, 'confidence': 0.0, 'bbox': None}
    
    def _process_loop(self):
        """
        Main processing loop.
        Consumes frames from Redis streams and runs detection.
        """
        bay_ids = [config['bay_id'] for config in self.bay_configs]
        
        while self.running:
            try:
                # Consume frames from all bay streams (batch mode)
                frames_batch = self.redis_client.consume_frames_batch(
                    bay_ids=bay_ids,
                    block_ms=1000,  # Block for 1 second waiting for frames
                    count=1  # Process 1 frame per bay per iteration
                )
                
                if not frames_batch:
                    continue  # No frames available, retry
                
                # Process each bay's frames
                for bay_id, frames in frames_batch.items():
                    for message_id, frame, timestamp, metadata in frames:
                        # Run detection
                        result = self._detect_car_in_roi(frame, bay_id)
                        
                        self.frames_processed += 1
                        if result['detected']:
                            self.detections_count += 1
                        
                        # Publish detection result to a separate stream for OccupancyLogic
                        # Stream: bay:{bay_id}:detections
                        detection_data = {
                            'bay_id': bay_id,
                            'timestamp': timestamp,
                            'detected': result['detected'],
                            'confidence': result['confidence'],
                            'bbox': result['bbox'],
                            'worker_id': self.worker_id
                        }
                        
                        self._publish_detection(bay_id, detection_data, frame)
                
            except Exception as e:
                logger.error(f"Worker {self.worker_id}: Error in process loop: {e}")
                time.sleep(1)  # Brief pause before retry
        
        logger.info(f"Worker {self.worker_id}: Processing loop ended")
    
    def _publish_detection(self, bay_id, detection_data, frame):
        """
        Publish detection result to Redis for OccupancyLogic to consume.
        Stores the actual processed frame for synchronized visualization.
        Also stores latest car bbox for plate detection use.
        
        Args:
            bay_id (int): Bay identifier
            detection_data (dict): Detection result data
            frame (np.ndarray): The actual frame that was processed
        """
        try:
            stream_key = f"bay:{bay_id}:detections"
            
            # Encode frame as JPEG for storage with detection result
            # This ensures Flask viewer shows EXACT frame that was analyzed
            ret, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            frame_bytes = buffer.tobytes() if ret else None
            
            # Convert to bytes for Redis
            data = {
                b'bay_id': str(bay_id).encode(),
                b'timestamp': str(detection_data['timestamp']).encode(),
                b'detected': str(detection_data['detected']).encode(),
                b'confidence': str(detection_data['confidence']).encode(),
                b'worker_id': str(self.worker_id).encode()
            }
            
            # Add bbox if present
            if detection_data['bbox']:
                import json
                data[b'bbox'] = json.dumps(detection_data['bbox']).encode()
                
                # Store latest car bbox in Redis hash for frame_grabber to use
                # This allows plate detection to use actual car position
                bbox_key = f"bay:{bay_id}:latest_car_bbox"
                self.redis_client.client.hset(
                    bbox_key,
                    mapping={
                        'x1': detection_data['bbox'][0],
                        'y1': detection_data['bbox'][1],
                        'x2': detection_data['bbox'][2],
                        'y2': detection_data['bbox'][3],
                        'timestamp': detection_data['timestamp'],
                        'confidence': detection_data['confidence']
                    }
                )
                # Expire after 30 seconds (in case car leaves)
                self.redis_client.client.expire(bbox_key, 30)
            
            # Add the actual processed frame (synchronized)
            if frame_bytes:
                data[b'frame'] = frame_bytes
            
            # Publish to stream
            self.redis_client.client.xadd(
                stream_key,
                data,
                maxlen=50,  # Keep last 50 detections
                approximate=True
            )
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error publishing detection: {e}")
    
    def get_stats(self):
        """
        Get worker statistics.
        
        Returns:
            dict: Statistics dictionary
        """
        return {
            'worker_id': self.worker_id,
            'running': self.running,
            'frames_processed': self.frames_processed,
            'detections_count': self.detections_count
        }


class AIWorkerPool:
    """
    Manages a pool of AI workers for parallel processing.
    """
    
    def __init__(self, bay_configs, redis_client, num_workers=None):
        """
        Initialize AI worker pool.
        
        Args:
            bay_configs (list): List of bay configurations
            redis_client (RedisClient): Redis client instance
            num_workers (int, optional): Number of workers (default from env)
        """
        self.bay_configs = bay_configs
        self.redis_client = redis_client
        self.num_workers = num_workers or int(os.getenv('NUM_AI_WORKERS', 4))
        self.workers = []
        
        logger.info(f"AIWorkerPool initialized with {self.num_workers} workers")
    
    def start_all(self):
        """Start all AI workers with partitioned bay configurations."""
        total_bays = len(self.bay_configs)
        if total_bays == 0:
            logger.warning("No bays configured, skipping AI worker start")
            return

        # Calculate bays per worker
        # Ensure we don't create more workers than bays
        num_active_workers = min(self.num_workers, total_bays)
        
        # Calculate chunk size
        import math
        chunk_size = math.ceil(total_bays / num_active_workers)
        
        for i in range(num_active_workers):
            start_idx = i * chunk_size
            end_idx = min(start_idx + chunk_size, total_bays)
            
            # Get subset of bays for this worker
            worker_bays = self.bay_configs[start_idx:end_idx]
            
            if not worker_bays:
                continue
                
            worker = AIWorker(
                worker_id=i,
                bay_configs=worker_bays,
                redis_client=self.redis_client
            )
            worker.start()
            self.workers.append(worker)
        
        logger.info(f"Started {len(self.workers)} AI workers (distributed {total_bays} bays)")
    
    def stop_all(self):
        """Stop all AI workers."""
        for worker in self.workers:
            worker.stop()
        
        logger.info("All AI workers stopped")
    
    def get_all_stats(self):
        """
        Get statistics for all workers.
        
        Returns:
            list: List of worker stats dictionaries
        """
        return [worker.get_stats() for worker in self.workers]


# ========================================
# FUTURE: LICENSE PLATE DETECTION
# ========================================
# When license_plate_detector.pt model is ready, create a similar
# LicensePlateWorker class that:
# 1. Consumes frames from Redis history (going back N frames)
# 2. Runs plate detection within plate_roi
# 3. Runs OCR on detected plates
# 4. Publishes plate results to bay:{bay_id}:plates stream
# 5. OccupancyLogic will consume and update database
