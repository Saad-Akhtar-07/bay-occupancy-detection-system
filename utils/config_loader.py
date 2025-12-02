"""
Configuration Loader for Bay Occupancy Detection System

Loads and validates:
- Bay ROI configurations from JSON file
- Merges database bay data with ROI configs
- Validates polygon coordinates
"""

import json
import os
import logging
import numpy as np

logger = logging.getLogger(__name__)


def load_roi_config(config_path='config/bay_roi_config.json'):
    """
    Load ROI configuration from JSON file.
    
    Args:
        config_path (str): Path to ROI configuration file
    
    Returns:
        dict: {bay_id: {car_roi: [...], plate_roi: [...]}}
    """
    try:
        if not os.path.exists(config_path):
            logger.error(f"ROI config file not found: {config_path}")
            return {}
        
        with open(config_path, 'r') as f:
            config = json.load(f)
        
        # Filter out metadata fields (starting with _)
        roi_config = {
            bay_id: data 
            for bay_id, data in config.items() 
            if not bay_id.startswith('_')
        }
        
        logger.info(f"Loaded ROI configuration for {len(roi_config)} bays")
        return roi_config
        
    except Exception as e:
        logger.error(f"Error loading ROI config: {e}")
        return {}


def validate_polygon(polygon, min_points=3):
    """
    Validate polygon coordinates.
    
    Args:
        polygon (list): List of [x, y] coordinate pairs
        min_points (int): Minimum number of points required
    
    Returns:
        bool: True if valid, False otherwise
    """
    try:
        if not isinstance(polygon, list):
            return False
        
        if len(polygon) < min_points:
            logger.warning(f"Polygon has fewer than {min_points} points")
            return False
        
        # Check each point is [x, y]
        for point in polygon:
            if not isinstance(point, list) or len(point) != 2:
                logger.warning(f"Invalid point format: {point}")
                return False
            
            # Check coordinates are numeric
            if not all(isinstance(coord, (int, float)) for coord in point):
                logger.warning(f"Non-numeric coordinates: {point}")
                return False
        
        return True
        
    except Exception as e:
        logger.error(f"Error validating polygon: {e}")
        return False


def load_bay_configs(db_manager, roi_config_path='config/bay_roi_config.json'):
    """
    Load complete bay configurations by merging database data with ROI configs.
    Only returns bays that exist in BOTH the database (enabled) AND ROI config.
    
    Args:
        db_manager: DatabaseManager instance
        roi_config_path (str): Path to ROI configuration file
    
    Returns:
        list: List of bay configurations
              [{bay_id, bay_name, rtsp_url, car_roi, plate_roi}, ...]
    """
    try:
        # Load enabled bays from database
        db_bays = db_manager.get_enabled_bays()
        
        # Load ROI configurations
        roi_configs = load_roi_config(roi_config_path)
        
        # Merge configurations
        bay_configs = []
        for bay in db_bays:
            bay_id = str(bay['bay_id'])
            
            # Check if ROI config exists for this bay
            if bay_id not in roi_configs:
                logger.warning(f"No ROI config found for bay {bay_id}, skipping")
                continue
            
            roi_data = roi_configs[bay_id]
            
            # Validate car ROI
            if 'car_roi' not in roi_data:
                logger.warning(f"No car_roi defined for bay {bay_id}, skipping")
                continue
            
            if not validate_polygon(roi_data['car_roi']):
                logger.warning(f"Invalid car_roi for bay {bay_id}, skipping")
                continue
            
            # Validate plate ROI (optional for now, required in future)
            if 'plate_roi' in roi_data:
                if not validate_polygon(roi_data['plate_roi']):
                    logger.warning(f"Invalid plate_roi for bay {bay_id}")
                    # Don't skip - plate detection is future feature
            
            # Create merged config
            config = {
                'bay_id': bay['bay_id'],
                'bay_name': bay['bay_name'],
                'rtsp_url': bay['camera_rtsp_url'],
                'car_roi': np.array(roi_data['car_roi'], dtype=np.int32),
                'plate_roi': np.array(roi_data['plate_roi'], dtype=np.int32) if 'plate_roi' in roi_data else None
            }
            
            bay_configs.append(config)
        
        logger.info(f"Loaded {len(bay_configs)} complete bay configurations")
        
        if len(bay_configs) == 0:
            logger.warning("No valid bay configurations found! Check that:")
            logger.warning("  1. Bays are enabled in database (camera_enabled = TRUE)")
            logger.warning("  2. ROI configs exist in bay_roi_config.json")
            logger.warning("  3. Bay IDs match between database and ROI config")
        
        return bay_configs
        
    except Exception as e:
        logger.error(f"Error loading bay configurations: {e}")
        return []


def get_bay_config_by_id(bay_configs, bay_id):
    """
    Get configuration for a specific bay.
    
    Args:
        bay_configs (list): List of bay configurations
        bay_id (int): Bay identifier
    
    Returns:
        dict: Bay configuration or None if not found
    """
    for config in bay_configs:
        if config['bay_id'] == bay_id:
            return config
    return None
