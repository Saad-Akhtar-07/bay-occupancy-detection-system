"""
Redis Client for Bay Occupancy Detection System

Handles Redis operations including:
- Frame streaming (publishing and consuming)
- Frame history buffering (for future license plate detection)
- Connection pooling for performance

Frame Streams: bay:{bay_id}:frames
Frame History: bay:{bay_id}:history (circular buffer)
"""

import redis
from redis import ConnectionPool
import json
import pickle
import os
from dotenv import load_dotenv
import logging
import numpy as np
import cv2

# Load environment variables
load_dotenv()

logger = logging.getLogger(__name__)


class RedisClient:
    """Manages Redis connections and operations with connection pooling."""
    
    def __init__(self):
        """Initialize Redis connection pool."""
        try:
            self.pool = ConnectionPool(
                host=os.getenv('REDIS_HOST', 'localhost'),
                port=int(os.getenv('REDIS_PORT', 6379)),
                db=int(os.getenv('REDIS_DB', 0)),
                password=os.getenv('REDIS_PASSWORD', None) or None,
                max_connections=int(os.getenv('REDIS_POOL_MAX_CONN', 20)),
                decode_responses=False  # We'll handle binary data (frames)
            )
            self.client = redis.Redis(connection_pool=self.pool)
            
            # Test connection
            self.client.ping()
            logger.info("Redis connection pool initialized successfully")
            
        except Exception as e:
            logger.error(f"Failed to initialize Redis connection pool: {e}")
            raise
    
    def close(self):
        """Close Redis connection pool."""
        if self.pool:
            self.pool.disconnect()
            logger.info("Redis connection pool closed")
    
    # ========================================
    # FRAME STREAMING
    # ========================================
    
    def publish_frame(self, bay_id, frame, timestamp, metadata=None):
        """
        Publish a frame to the bay-specific Redis stream.
        
        Args:
            bay_id (int): Bay identifier
            frame (np.ndarray): OpenCV frame (BGR image)
            timestamp (float): Frame timestamp
            metadata (dict, optional): Additional metadata
        
        Returns:
            str: Stream message ID or None on failure
        """
        try:
            stream_key = f"bay:{bay_id}:frames"
            
            # Check if PNG encoding is requested (for plate detection)
            use_png = metadata and metadata.get('use_png', False)
            
            if use_png:
                # Use lossless PNG for plate frames (better OCR accuracy)
                success, frame_bytes = cv2.imencode('.png', frame)
                encoding_type = b'png'
            else:
                # Use JPEG compression for general streaming (memory efficiency)
                jpeg_quality = int(os.getenv('FRAME_JPEG_QUALITY', 85))
                success, frame_bytes = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
                encoding_type = b'jpeg'
            
            if not success:
                logger.error(f"Failed to encode frame for bay {bay_id}")
                return None
            
            frame_bytes = frame_bytes.tobytes()
            
            # Prepare stream data
            data = {
                b'frame': frame_bytes,
                b'timestamp': str(timestamp).encode(),
                b'bay_id': str(bay_id).encode(),
                b'encoding': encoding_type  # Mark encoding type
            }
            
            # Add optional metadata
            if metadata:
                data[b'metadata'] = json.dumps(metadata).encode()
            
            # Add to stream with automatic trimming (keep last 100 messages)
            message_id = self.client.xadd(
                stream_key,
                data,
                maxlen=100,
                approximate=True
            )
            
            return message_id.decode() if message_id else None
            
        except Exception as e:
            logger.error(f"Error publishing frame for bay {bay_id}: {e}")
            return None
    
    def consume_frames(self, bay_id, block_ms=1000, count=1):
        """
        Consume frames from the bay-specific Redis stream.
        
        Args:
            bay_id (int): Bay identifier
            block_ms (int): Milliseconds to block waiting for new messages
            count (int): Maximum number of messages to read
        
        Returns:
            list: List of tuples (message_id, frame, timestamp, metadata)
        """
        try:
            stream_key = f"bay:{bay_id}:frames"
            
            # Read from stream (blocking)
            messages = self.client.xread(
                {stream_key: '$'},  # Read only new messages
                count=count,
                block=block_ms
            )
            
            if not messages:
                return []
            
            # Parse messages
            results = []
            for stream, message_list in messages:
                for message_id, data in message_list:
                    # Decode frame based on encoding type
                    encoding = data.get(b'encoding', b'pickle').decode()
                    
                    if encoding == 'jpeg':
                        # Decode JPEG to numpy array
                        frame_bytes = np.frombuffer(data[b'frame'], dtype=np.uint8)
                        frame = cv2.imdecode(frame_bytes, cv2.IMREAD_COLOR)
                    else:
                        # Backward compatibility: pickle format
                        frame = pickle.loads(data[b'frame'])
                    
                    timestamp = float(data[b'timestamp'])
                    metadata = json.loads(data[b'metadata']) if b'metadata' in data else None
                    
                    results.append((message_id.decode(), frame, timestamp, metadata))
            
            return results
            
        except Exception as e:
            logger.error(f"Error consuming frames for bay {bay_id}: {e}")
            return []
    
    def consume_frames_batch(self, bay_ids, block_ms=1000, count=1):
        """
        Consume frames from multiple bay streams simultaneously.
        Useful for AI workers processing multiple bays.
        
        Args:
            bay_ids (list): List of bay identifiers
            block_ms (int): Milliseconds to block waiting for new messages
            count (int): Maximum number of messages per stream
        
        Returns:
            dict: {bay_id: [(message_id, frame, timestamp, metadata), ...]}
        """
        try:
            # Build stream dict
            streams = {f"bay:{bay_id}:frames": '$' for bay_id in bay_ids}
            
            # Read from multiple streams
            messages = self.client.xread(streams, count=count, block=block_ms)
            
            if not messages:
                return {}
            
            # Parse messages by bay
            results = {}
            for stream, message_list in messages:
                # Extract bay_id from stream key
                bay_id = int(stream.decode().split(':')[1])
                
                bay_frames = []
                for message_id, data in message_list:
                    # Decode frame based on encoding type
                    encoding = data.get(b'encoding', b'pickle').decode()
                    
                    if encoding == 'jpeg':
                        # Decode JPEG to numpy array
                        frame_bytes = np.frombuffer(data[b'frame'], dtype=np.uint8)
                        frame = cv2.imdecode(frame_bytes, cv2.IMREAD_COLOR)
                    else:
                        # Backward compatibility: pickle format
                        frame = pickle.loads(data[b'frame'])
                    
                    timestamp = float(data[b'timestamp'])
                    metadata = json.loads(data[b'metadata']) if b'metadata' in data else None
                    
                    bay_frames.append((message_id.decode(), frame, timestamp, metadata))
                
                results[bay_id] = bay_frames
            
            return results
            
        except Exception as e:
            logger.error(f"Error consuming frames batch: {e}")
            return {}
    
    # ========================================
    # FRAME HISTORY (for future license plate detection)
    # ========================================
    
    def add_to_history(self, bay_id, frame, timestamp, metadata=None):
        """
        Add a frame to the bay's history buffer (circular buffer).
        This allows going back in time to find the best license plate image.
        
        Enhanced to store metadata (e.g., car bounding boxes) with each frame
        for adaptive plate detection based on actual car positions.
        
        Args:
            bay_id (int): Bay identifier
            frame (np.ndarray): OpenCV frame
            timestamp (float): Frame timestamp
            metadata (dict, optional): Additional data (e.g., {'car_bbox': [x1,y1,x2,y2]})
        
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            history_key = f"bay:{bay_id}:history"
            max_size = int(os.getenv('FRAME_HISTORY_SIZE', 15))
            
            # Check if PNG encoding is requested (for plate detection)
            use_png = metadata and metadata.get('use_png', False)
            
            if use_png:
                # Use lossless PNG for plate frames (better OCR accuracy)
                success, frame_bytes = cv2.imencode('.png', frame)
                encoding_type = 'png'
            else:
                # Use JPEG compression for general frames (memory efficiency)
                jpeg_quality = int(os.getenv('FRAME_JPEG_QUALITY', 85))
                success, frame_bytes = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
                encoding_type = 'jpeg'
            
            if not success:
                logger.error(f"Failed to encode frame for history bay {bay_id}")
                return False
            
            # Create history entry with optional metadata
            entry = {
                'frame': frame_bytes.tobytes(),
                'timestamp': timestamp,
                'encoding': encoding_type,
                'metadata': metadata if metadata else {}
            }
            entry_bytes = pickle.dumps(entry)
            
            # Add to list (right push)
            self.client.rpush(history_key, entry_bytes)
            
            # Trim to max size (keep only last N frames)
            self.client.ltrim(history_key, -max_size, -1)
            
            return True
            
        except Exception as e:
            logger.error(f"Error adding frame to history for bay {bay_id}: {e}")
            return False
    
    def get_history_frames(self, bay_id, count=None):
        """
        Retrieve recent frames from the bay's history buffer.
        
        Enhanced to return metadata (e.g., car bounding boxes) for adaptive
        plate detection based on actual car positions.
        
        Args:
            bay_id (int): Bay identifier
            count (int, optional): Number of frames to retrieve (default: all)
        
        Returns:
            list: List of tuples (frame, timestamp, metadata) ordered oldest to newest
        """
        try:
            history_key = f"bay:{bay_id}:history"
            
            # Get frames from history
            if count:
                entries = self.client.lrange(history_key, -count, -1)
            else:
                entries = self.client.lrange(history_key, 0, -1)
            
            # Deserialize entries
            results = []
            for entry_bytes in entries:
                try:
                    entry = pickle.loads(entry_bytes)
                    
                    # Decode frame based on encoding type
                    encoding = entry.get('encoding', 'pickle')
                    
                    if encoding == 'jpeg':
                        # Decode JPEG to numpy array
                        frame_bytes = np.frombuffer(entry['frame'], dtype=np.uint8)
                        frame = cv2.imdecode(frame_bytes, cv2.IMREAD_COLOR)
                    elif encoding == 'png':
                        # Decode PNG to numpy array
                        frame_bytes = np.frombuffer(entry['frame'], dtype=np.uint8)
                        frame = cv2.imdecode(frame_bytes, cv2.IMREAD_COLOR)
                    else:
                        # Backward compatibility: pickle format
                        frame = pickle.loads(entry['frame'])
                    
                    timestamp = entry['timestamp']
                    metadata = entry.get('metadata', {})  # Get metadata, default to empty dict
                    
                    results.append((frame, timestamp, metadata))
                    
                except Exception as e:
                    # Skip corrupted or incompatible entries (e.g., from old format)
                    logger.warning(f"Skipping corrupted history entry for bay {bay_id}: {str(e)[:100]}")
                    continue
            
            return results
            
        except Exception as e:
            logger.error(f"Error getting history frames for bay {bay_id}: {e}")
            return []
    
    def clear_history(self, bay_id):
        """
        Clear the frame history for a bay.
        
        Args:
            bay_id (int): Bay identifier
        """
        try:
            history_key = f"bay:{bay_id}:history"
            self.client.delete(history_key)
            logger.info(f"Cleared frame history for bay {bay_id}")
        except Exception as e:
            logger.error(f"Error clearing history for bay {bay_id}: {e}")
    
    # ========================================
    # UTILITY METHODS
    # ========================================
    
    def delete_stream(self, bay_id):
        """
        Delete the frame stream for a bay.
        Useful for cleanup or reset.
        
        Args:
            bay_id (int): Bay identifier
        """
        try:
            stream_key = f"bay:{bay_id}:frames"
            self.client.delete(stream_key)
            logger.info(f"Deleted stream for bay {bay_id}")
        except Exception as e:
            logger.error(f"Error deleting stream for bay {bay_id}: {e}")
    
    def get_stream_length(self, bay_id):
        """
        Get the number of messages in a bay's stream.
        
        Args:
            bay_id (int): Bay identifier
        
        Returns:
            int: Number of messages in stream
        """
        try:
            stream_key = f"bay:{bay_id}:frames"
            return self.client.xlen(stream_key)
        except Exception as e:
            logger.error(f"Error getting stream length for bay {bay_id}: {e}")
            return 0
