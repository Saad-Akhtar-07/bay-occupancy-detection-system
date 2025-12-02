"""
Storage Manager for Bay Occupancy Detection System

Handles saving snapshots to local storage:
- Entry snapshots (when car enters bay)
- Exit snapshots (when car exits bay)
- Future: License plate snapshots

Directory structure: storage/bays/bay_{id}/YYYY/MM/DD/
"""

import cv2
import os
from datetime import datetime
from pathlib import Path
import logging
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)


class StorageManager:
    """Manages snapshot storage for bay occupancy events."""
    
    def __init__(self, base_path=None):
        """
        Initialize storage manager.
        
        Args:
            base_path (str, optional): Base directory for storage (default from env)
        """
        self.base_path = base_path or os.getenv('STORAGE_BASE_PATH', 'storage/bays')
        self.snapshot_quality = int(os.getenv('SNAPSHOT_QUALITY', 85))
        
        # Create base directory if it doesn't exist
        Path(self.base_path).mkdir(parents=True, exist_ok=True)
        
        logger.info(f"StorageManager initialized with base path: {self.base_path}")
    
    def _get_bay_directory(self, bay_id, timestamp=None):
        """
        Get the directory path for a bay's snapshots.
        Creates directory structure: bay_{id}/YYYY/MM/DD/
        
        Args:
            bay_id (int): Bay identifier
            timestamp (datetime, optional): Timestamp for date-based path (default: now)
        
        Returns:
            str: Directory path
        """
        if timestamp is None:
            timestamp = datetime.now()
        
        # Format: storage/bays/bay_12/2025/11/26/
        directory = os.path.join(
            self.base_path,
            f"bay_{bay_id}",
            timestamp.strftime("%Y"),
            timestamp.strftime("%m"),
            timestamp.strftime("%d")
        )
        
        # Create directory if it doesn't exist
        Path(directory).mkdir(parents=True, exist_ok=True)
        
        return directory
    
    def save_entry_snapshot(self, bay_id, frame, timestamp=None):
        """
        Save entry snapshot when a car enters a bay.
        
        Args:
            bay_id (int): Bay identifier
            frame (np.ndarray): OpenCV frame (BGR image)
            timestamp (datetime, optional): Timestamp (default: now)
        
        Returns:
            str: Relative path to saved snapshot, or None on failure
        """
        try:
            if timestamp is None:
                timestamp = datetime.now()
            
            # Get directory
            directory = self._get_bay_directory(bay_id, timestamp)
            
            # Generate filename: entry_YYYYMMDD_HHMMSS.jpg
            filename = f"entry_{timestamp.strftime('%Y%m%d_%H%M%S')}.jpg"
            filepath = os.path.join(directory, filename)
            
            # Save image with specified quality
            cv2.imwrite(filepath, frame, [cv2.IMWRITE_JPEG_QUALITY, self.snapshot_quality])
            
            # Return relative path (for database storage)
            relative_path = os.path.relpath(filepath, start=self.base_path)
            
            logger.info(f"Saved entry snapshot for Bay {bay_id}: {relative_path}")
            return relative_path
            
        except Exception as e:
            logger.error(f"Error saving entry snapshot for Bay {bay_id}: {e}")
            return None
    
    def save_exit_snapshot(self, bay_id, frame, timestamp=None):
        """
        Save exit snapshot when a car exits a bay.
        
        Args:
            bay_id (int): Bay identifier
            frame (np.ndarray): OpenCV frame (BGR image)
            timestamp (datetime, optional): Timestamp (default: now)
        
        Returns:
            str: Relative path to saved snapshot, or None on failure
        """
        try:
            if timestamp is None:
                timestamp = datetime.now()
            
            # Get directory
            directory = self._get_bay_directory(bay_id, timestamp)
            
            # Generate filename: exit_YYYYMMDD_HHMMSS.jpg
            filename = f"exit_{timestamp.strftime('%Y%m%d_%H%M%S')}.jpg"
            filepath = os.path.join(directory, filename)
            
            # Save image with specified quality
            cv2.imwrite(filepath, frame, [cv2.IMWRITE_JPEG_QUALITY, self.snapshot_quality])
            
            # Return relative path (for database storage)
            relative_path = os.path.relpath(filepath, start=self.base_path)
            
            logger.info(f"Saved exit snapshot for Bay {bay_id}: {relative_path}")
            return relative_path
            
        except Exception as e:
            logger.error(f"Error saving exit snapshot for Bay {bay_id}: {e}")
            return None
    
    # ========================================
    # FUTURE: LICENSE PLATE SNAPSHOTS
    # ========================================
    def save_plate_snapshot(self, bay_id, frame, timestamp=None):
        """
        Save license plate snapshot.
        
        THIS IS A PLACEHOLDER FOR FUTURE IMPLEMENTATION.
        Will be used when license_plate_detector.pt model is added.
        
        Args:
            bay_id (int): Bay identifier
            frame (np.ndarray): OpenCV frame (BGR image) - cropped to plate region
            timestamp (datetime, optional): Timestamp (default: now)
        
        Returns:
            str: Relative path to saved snapshot, or None on failure
        """
        try:
            if timestamp is None:
                timestamp = datetime.now()
            
            # Get directory
            directory = self._get_bay_directory(bay_id, timestamp)
            
            # Generate filename: plate_YYYYMMDD_HHMMSS.jpg
            filename = f"plate_{timestamp.strftime('%Y%m%d_%H%M%S')}.jpg"
            filepath = os.path.join(directory, filename)
            
            # Save image with higher quality for OCR
            cv2.imwrite(filepath, frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
            
            # Return relative path (for database storage)
            relative_path = os.path.relpath(filepath, start=self.base_path)
            
            logger.info(f"Saved plate snapshot for Bay {bay_id}: {relative_path}")
            return relative_path
            
        except Exception as e:
            logger.error(f"Error saving plate snapshot for Bay {bay_id}: {e}")
            return None
    
    def get_snapshot_path(self, relative_path):
        """
        Get absolute path from relative path.
        
        Args:
            relative_path (str): Relative path from database
        
        Returns:
            str: Absolute path
        """
        return os.path.join(self.base_path, relative_path)
    
    def snapshot_exists(self, relative_path):
        """
        Check if a snapshot file exists.
        
        Args:
            relative_path (str): Relative path from database
        
        Returns:
            bool: True if file exists, False otherwise
        """
        full_path = self.get_snapshot_path(relative_path)
        return os.path.exists(full_path)
