"""
Frame Grabber Service for Bay Occupancy Detection System

Extracts frames from RTSP camera streams at a target FPS (default 3 FPS).
Each bay gets its own thread for parallel frame grabbing.

Features:
- Multi-threaded (one thread per bay)
- Rate-limited to target FPS
- Publishes frames to Redis streams
- Maintains frame history for future license plate detection
- Auto-reconnection on stream failure
- Optimized for low latency
"""

import cv2
import time
import threading
import logging
import os
from dotenv import load_dotenv
from utils.redis_client import RedisClient

load_dotenv()
logger = logging.getLogger(__name__)


class FrameGrabber:
    """
    Grabs frames from an RTSP stream and publishes to Redis.
    One instance per bay, runs in its own thread.
    """
    
    def __init__(self, bay_id, bay_name, rtsp_url, redis_client, target_fps=None):
        """
        Initialize frame grabber for a specific bay.
        
        Args:
            bay_id (int): Bay identifier
            bay_name (str): Bay name for logging
            rtsp_url (str): RTSP camera URL
            redis_client (RedisClient): Redis client instance
            target_fps (int, optional): Target frames per second (default from env)
        """
        self.bay_id = bay_id
        self.bay_name = bay_name
        self.rtsp_url = rtsp_url
        self.redis_client = redis_client
        self.target_fps = target_fps or int(os.getenv('TARGET_FPS', 3))
        self.frame_interval = 1.0 / self.target_fps
        
        self.running = False
        self.thread = None
        self.cap = None
        
        # Statistics
        self.frames_grabbed = 0
        self.frames_published = 0
        self.last_frame_time = 0
        
        logger.info(f"FrameGrabber initialized for Bay {bay_id} ({bay_name}) @ {target_fps} FPS")
    
    def start(self):
        """Start the frame grabbing thread."""
        if self.running:
            logger.warning(f"FrameGrabber for Bay {self.bay_id} is already running")
            return
        
        self.running = True
        self.thread = threading.Thread(target=self._grab_loop, daemon=True)
        self.thread.start()
        logger.info(f"FrameGrabber started for Bay {self.bay_id} ({self.bay_name})")
    
    def stop(self):
        """Stop the frame grabbing thread."""
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)
        
        if self.cap:
            self.cap.release()
        
        logger.info(f"FrameGrabber stopped for Bay {self.bay_id}. "
                   f"Stats: {self.frames_grabbed} grabbed, {self.frames_published} published")
    
    def _connect_stream(self):
        """
        Connect to RTSP stream with optimized settings for low latency.
        
        Returns:
            bool: True if connection successful, False otherwise
        """
        try:
            # Release existing connection if any
            if self.cap:
                self.cap.release()
            
            # Create VideoCapture with optimizations
            # self.cap = cv2.VideoCapture(self.rtsp_url)
            self.cap = cv2.VideoCapture(self.rtsp_url, cv2.CAP_FFMPEG)
            
            # Optimization: Minimize buffer to reduce latency
            buffer_size = int(os.getenv('RTSP_BUFFER_SIZE', 1))
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, buffer_size)
            
            # Optimization: Set target FPS (may not work with all cameras)
            self.cap.set(cv2.CAP_PROP_FPS, self.target_fps)
            
            # Test connection
            if not self.cap.isOpened():
                logger.error(f"Failed to open RTSP stream for Bay {self.bay_id}")
                return False
            
            # Try to read one frame to verify
            ret, _ = self.cap.read()
            if not ret:
                logger.error(f"Failed to read initial frame from Bay {self.bay_id}")
                return False
            
            logger.info(f"Connected to RTSP stream for Bay {self.bay_id}")
            return True
            
        except Exception as e:
            logger.error(f"Error connecting to stream for Bay {self.bay_id}: {e}")
            return False
    
    def _grab_loop(self):
        """
        Main frame grabbing loop.
        Runs in a separate thread.
        """
        reconnect_delay = 5  # seconds
        auto_reconnect = os.getenv('RTSP_AUTO_RECONNECT', 'true').lower() == 'true'
        
        while self.running:
            # Connect to stream
            if not self._connect_stream():
                if auto_reconnect:
                    logger.warning(f"Retrying connection for Bay {self.bay_id} in {reconnect_delay}s...")
                    time.sleep(reconnect_delay)
                    continue
                else:
                    logger.error(f"Auto-reconnect disabled. Stopping grabber for Bay {self.bay_id}")
                    break
            
            # Frame grabbing loop
            while self.running:
                try:
                    loop_start = time.time()
                    
                    # Read frame
                    ret, frame = self.cap.read()
                    
                    if not ret:
                        logger.warning(f"Failed to read frame from Bay {self.bay_id}. Reconnecting...")
                        break  # Break to reconnect
                    
                    self.frames_grabbed += 1
                    current_time = time.time()
                    
                    # Rate limiting: Only process if enough time has passed
                    if current_time - self.last_frame_time >= self.frame_interval:
                        # Optimization: Resize frame to reduce memory/bandwidth
                        # Default to 0 (no resize) to ensure maximum quality for OCR
                        resize_width = int(os.getenv('FRAME_RESIZE_WIDTH', 0))
                        resize_height = int(os.getenv('FRAME_RESIZE_HEIGHT', 0))
                        
                        if resize_width > 0 and resize_height > 0:
                            # Only resize if dimensions are different
                            if frame.shape[1] != resize_width or frame.shape[0] != resize_height:
                                frame = cv2.resize(frame, (resize_width, resize_height), 
                                                 interpolation=cv2.INTER_AREA)
                        
                        # Publish frame to Redis stream
                        message_id = self.redis_client.publish_frame(
                            bay_id=self.bay_id,
                            frame=frame,
                            timestamp=current_time,
                            metadata={'bay_name': self.bay_name}
                        )
                        
                        if message_id:
                            self.frames_published += 1
                            
                            # Retrieve latest car bbox from Redis (if available)
                            # This bbox is set by ai_worker when a car is detected
                            bbox_metadata = {}
                            try:
                                bbox_key = f"bay:{self.bay_id}:latest_car_bbox"
                                bbox_data = self.redis_client.client.hgetall(bbox_key)
                                
                                if bbox_data:
                                    # Convert bytes to proper types
                                    car_bbox = [
                                        float(bbox_data[b'x1']),
                                        float(bbox_data[b'y1']),
                                        float(bbox_data[b'x2']),
                                        float(bbox_data[b'y2'])
                                    ]
                                    bbox_metadata = {
                                        'car_bbox': car_bbox,
                                        'car_confidence': float(bbox_data[b'confidence']),
                                        'use_png': True  # Use lossless PNG for better OCR
                                    }
                            except Exception:
                                # No bbox available (no car detected yet), that's okay
                                pass
                            
                            # Add to history buffer with bbox metadata (for license plate detection)
                            self.redis_client.add_to_history(
                                bay_id=self.bay_id,
                                frame=frame,
                                timestamp=current_time,
                                metadata=bbox_metadata
                            )
                        
                        self.last_frame_time = current_time
                    
                    # Sleep to maintain target FPS
                    elapsed = time.time() - loop_start
                    sleep_time = max(0, self.frame_interval - elapsed)
                    if sleep_time > 0:
                        time.sleep(sleep_time)
                    
                except Exception as e:
                    logger.error(f"Error in grab loop for Bay {self.bay_id}: {e}")
                    time.sleep(1)  # Brief pause before retry
            
            # If we broke out of inner loop and auto-reconnect is enabled, retry
            if self.running and auto_reconnect:
                logger.info(f"Reconnecting to Bay {self.bay_id} in {reconnect_delay}s...")
                time.sleep(reconnect_delay)
        
        # Cleanup
        if self.cap:
            self.cap.release()
        
        logger.info(f"Frame grabbing loop ended for Bay {self.bay_id}")
    
    def get_stats(self):
        """
        Get grabber statistics.
        
        Returns:
            dict: Statistics dictionary
        """
        return {
            'bay_id': self.bay_id,
            'bay_name': self.bay_name,
            'running': self.running,
            'frames_grabbed': self.frames_grabbed,
            'frames_published': self.frames_published,
            'target_fps': self.target_fps
        }


class FrameGrabberManager:
    """
    Manages multiple FrameGrabber instances (one per bay).
    """
    
    def __init__(self, bay_configs, redis_client):
        """
        Initialize frame grabber manager.
        
        Args:
            bay_configs (list): List of bay configurations
            redis_client (RedisClient): Redis client instance
        """
        self.bay_configs = bay_configs
        self.redis_client = redis_client
        self.grabbers = {}
        
        logger.info(f"FrameGrabberManager initialized for {len(bay_configs)} bays")
    
    def start_all(self):
        """Start frame grabbers for all configured bays."""
        for config in self.bay_configs:
            grabber = FrameGrabber(
                bay_id=config['bay_id'],
                bay_name=config['bay_name'],
                rtsp_url=config['rtsp_url'],
                redis_client=self.redis_client
            )
            grabber.start()
            self.grabbers[config['bay_id']] = grabber
        
        logger.info(f"Started {len(self.grabbers)} frame grabbers")
    
    def stop_all(self):
        """Stop all frame grabbers."""
        for bay_id, grabber in self.grabbers.items():
            grabber.stop()
        
        logger.info("All frame grabbers stopped")
    
    def get_all_stats(self):
        """
        Get statistics for all grabbers.
        
        Returns:
            dict: {bay_id: stats_dict}
        """
        return {
            bay_id: grabber.get_stats() 
            for bay_id, grabber in self.grabbers.items()
        }
