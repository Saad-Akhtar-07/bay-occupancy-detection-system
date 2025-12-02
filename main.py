

import os
import sys
import signal
import time
import logging
from datetime import datetime
from dotenv import load_dotenv

# Import components
from database.db_manager import DatabaseManager
from utils.redis_client import RedisClient
from utils.config_loader import load_bay_configs
from services.frame_grabber import FrameGrabberManager
from services.ai_worker import AIWorkerPool
from services.storage_manager import StorageManager
from services.occupancy_logic import OccupancyLogicManager

# Load environment variables
load_dotenv()

# Setup logging
def setup_logging():
    """Configure logging for the application."""
    log_level = os.getenv('LOG_LEVEL', 'INFO').upper()
    log_file = os.getenv('LOG_FILE', 'logs/bay_detection.log')
    
    # Create logs directory if it doesn't exist
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    
    # Configure logging
    logging.basicConfig(
        level=getattr(logging, log_level),
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_file),
            logging.StreamHandler(sys.stdout)
        ]
    )
    
    return logging.getLogger(__name__)

logger = setup_logging()

# License plate detection (optional) - import after logger is set up
try:
    from services.plate_worker import LicensePlateWorkerPool
    PLATE_DETECTION_AVAILABLE = True
except ImportError:
    logger.warning("Plate worker module not available")
    PLATE_DETECTION_AVAILABLE = False


class BayDetectionOrchestrator:
    """
    Main orchestrator for the bay occupancy detection system.
    Manages all components and coordinates their lifecycle.
    """
    
    def __init__(self):
        """Initialize the orchestrator."""
        self.db_manager = None
        self.redis_client = None
        self.storage_manager = None
        self.frame_grabber_manager = None
        self.ai_worker_pool = None
        self.occupancy_logic_manager = None
        self.plate_worker_pool = None  # License plate detection workers
        self.bay_configs = []
        self.running = False
        
        logger.info("=" * 80)
        logger.info("Bay Occupancy Detection System - Starting")
        logger.info("=" * 80)
    
    def initialize(self):
        """
        Initialize all components.
        
        Returns:
            bool: True if initialization successful, False otherwise
        """
        try:
            # 1. Initialize Database
            logger.info("Initializing database connection...")
            self.db_manager = DatabaseManager()
            logger.info("[OK] Database connected")
            
            # 2. Initialize Redis
            logger.info("Initializing Redis connection...")
            self.redis_client = RedisClient()
            logger.info("[OK] Redis connected")
            
            # 3. Load Bay Configurations
            logger.info("Loading bay configurations...")
            self.bay_configs = load_bay_configs(self.db_manager)
            
            if len(self.bay_configs) == 0:
                logger.error("No valid bay configurations found!")
                logger.error("Please check:")
                logger.error("  1. Database connection and enabled bays")
                logger.error("  2. ROI configuration file (config/bay_roi_config.json)")
                logger.error("  3. Bay IDs match between database and ROI config")
                return False
            
            logger.info(f"[OK] Loaded {len(self.bay_configs)} bay configurations:")
            for config in self.bay_configs:
                logger.info(f"  - Bay {config['bay_id']}: {config['bay_name']}")
            
            # 4. Initialize Storage Manager
            logger.info("Initializing storage manager...")
            self.storage_manager = StorageManager()
            logger.info("[OK] Storage manager ready")
            
            # 5. Initialize Frame Grabber Manager
            logger.info("Initializing frame grabbers...")
            self.frame_grabber_manager = FrameGrabberManager(
                bay_configs=self.bay_configs,
                redis_client=self.redis_client
            )
            logger.info("[OK] Frame grabber manager ready")
            
            # 6. Initialize AI Worker Pool
            logger.info("Initializing AI worker pool...")
            self.ai_worker_pool = AIWorkerPool(
                bay_configs=self.bay_configs,
                redis_client=self.redis_client
            )
            logger.info("[OK] AI worker pool ready")
            
            # 7. Initialize Occupancy Logic Manager
            logger.info("Initializing occupancy logic manager...")
            self.occupancy_logic_manager = OccupancyLogicManager(
                bay_configs=self.bay_configs,
                redis_client=self.redis_client,
                db_manager=self.db_manager,
                storage_manager=self.storage_manager
            )
            logger.info("[OK] Occupancy logic manager ready")
            
            # 8. Initialize License Plate Worker Pool (if enabled)
            plate_detection_enabled = os.getenv('ENABLE_PLATE_DETECTION', 'false').lower() == 'true'
            
            if plate_detection_enabled and PLATE_DETECTION_AVAILABLE:
                logger.info("Initializing license plate worker pool...")
                self.plate_worker_pool = LicensePlateWorkerPool(
                    bay_configs=self.bay_configs,
                    redis_client=self.redis_client,
                    db_manager=self.db_manager
                )
                logger.info("[OK] License plate worker pool ready")
            elif plate_detection_enabled:
                logger.warning("License plate detection enabled but module not available!")
                logger.warning("Install dependencies: pip install easyocr")
            else:
                logger.info("License plate detection disabled (ENABLE_PLATE_DETECTION=false)")
            
            logger.info("=" * 80)
            logger.info("All components initialized successfully")
            logger.info("=" * 80)
            return True
            
        except Exception as e:
            logger.error(f"Initialization failed: {e}", exc_info=True)
            return False
    
    def start(self):
        """Start all components."""
        try:
            logger.info("Starting all components...")
            
            # Start in order: FrameGrabbers → AI Workers → Occupancy Logic
            
            logger.info("Starting frame grabbers...")
            self.frame_grabber_manager.start_all()
            time.sleep(2)  # Give grabbers time to connect
            
            logger.info("Starting AI worker pool...")
            self.ai_worker_pool.start_all()
            time.sleep(1)
            
            logger.info("Starting occupancy logic manager...")
            self.occupancy_logic_manager.start()
            
            # Start plate workers if enabled
            if self.plate_worker_pool:
                logger.info("Starting license plate worker pool...")
                self.plate_worker_pool.start_all()
                time.sleep(0.5)
            
            self.running = True
            
            logger.info("=" * 80)
            logger.info("Bay Occupancy Detection System - RUNNING")
            logger.info("="* 80)
            logger.info("Press Ctrl+C to stop")
            
        except Exception as e:
            logger.error(f"Error starting components: {e}", exc_info=True)
            self.stop()
    
    def stop(self):
        """Stop all components gracefully."""
        if not self.running:
            return
        
        logger.info("=" * 80)
        logger.info("Shutting down Bay Occupancy Detection System...")
        logger.info("=" * 80)
        
        self.running = False
        
        # Stop in reverse order: Occupancy Logic → AI Workers → FrameGrabbers
        
        if self.occupancy_logic_manager:
            logger.info("Stopping occupancy logic manager...")
            self.occupancy_logic_manager.stop()
        
        if self.ai_worker_pool:
            logger.info("Stopping AI worker pool...")
            self.ai_worker_pool.stop_all()
        
        if self.plate_worker_pool:
            logger.info("Stopping license plate worker pool...")
            self.plate_worker_pool.stop_all()
        
        if self.frame_grabber_manager:
            logger.info("Stopping frame grabbers...")
            self.frame_grabber_manager.stop_all()
        
        # Close connections
        if self.redis_client:
            logger.info("Closing Redis connection...")
            self.redis_client.close()
        
        if self.db_manager:
            logger.info("Closing database connections...")
            self.db_manager.close_all_connections()
        
        logger.info("=" * 80)
        logger.info("Shutdown complete")
        logger.info("=" * 80)
    
    def run(self):
        """
        Main run loop.
        Monitors system health and handles graceful shutdown.
        """
        # Initialize
        if not self.initialize():
            logger.error("Initialization failed. Exiting.")
            return
        
        # Start components
        self.start()
        
        # Monitor loop
        try:
            status_interval = 30  # Print status every 30 seconds
            last_status_time = time.time()
            
            while self.running:
                time.sleep(1)
                
                # Periodic status logging
                if time.time() - last_status_time >= status_interval:
                    self._log_status()
                    last_status_time = time.time()
                
        except KeyboardInterrupt:
            logger.info("\nReceived interrupt signal (Ctrl+C)")
        except Exception as e:
            logger.error(f"Error in main loop: {e}", exc_info=True)
        finally:
            self.stop()
    
    def _log_status(self):
        """Log system status."""
        logger.info("-" * 80)
        logger.info("SYSTEM STATUS")
        logger.info("-" * 80)
        
        # Frame grabber stats
        if self.frame_grabber_manager:
            grabber_stats = self.frame_grabber_manager.get_all_stats()
            total_frames = sum(s['frames_published'] for s in grabber_stats.values())
            logger.info(f"Frame Grabbers: {len(grabber_stats)} active, {total_frames} total frames published")
        
        # AI worker stats
        if self.ai_worker_pool:
            worker_stats = self.ai_worker_pool.get_all_stats()
            total_processed = sum(s['frames_processed'] for s in worker_stats)
            total_detections = sum(s['detections_count'] for s in worker_stats)
            logger.info(f"AI Workers: {len(worker_stats)} active, {total_processed} frames processed, "
                       f"{total_detections} detections")
        
        # Occupancy states
        if self.occupancy_logic_manager:
            states = self.occupancy_logic_manager.get_all_states()
            occupied_count = sum(1 for s in states.values() if s['state'] == 'occupied')
            logger.info(f"Bay Occupancy: {occupied_count}/{len(states)} bays occupied")
            
            for bay_id, state in states.items():
                logger.info(f"  Bay {bay_id}: {state['state'].upper()} "
                          f"(Session: {state['session_id'] or 'None'})")
        
        # Plate worker stats
        if self.plate_worker_pool:
            plate_stats = self.plate_worker_pool.get_all_stats()
            total_processed = sum(s['plates_processed'] for s in plate_stats)
            total_detected = sum(s['plates_detected'] for s in plate_stats)
            logger.info(f"Plate Workers: {len(plate_stats)} active, "
                       f"{total_processed} requests processed, {total_detected} plates detected")
        
        logger.info("-" * 80)


def signal_handler(sig, frame):
    """Handle interrupt signals for graceful shutdown."""
    logger.info("\nReceived signal to terminate")
    sys.exit(0)


def main():
    """Main entry point."""
    # Register signal handlers
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Create and run orchestrator
    orchestrator = BayDetectionOrchestrator()
    orchestrator.run()


if __name__ == "__main__":
    main()
