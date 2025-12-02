"""
Occupancy Logic Service for Bay Occupancy Detection System

Implements state machine for tracking bay occupancy:
- EMPTY: No car detected
- ENTERING: Car detected, waiting for entry patience
- OCCUPIED: Car confirmed in bay
- EXITING: No car detected, waiting for exit patience

Features:
- Entry patience: Prevents false positives from passing vehicles
- Exit patience: Prevents false exits from temporary occlusions
- Database integration: Creates/updates occupancy sessions
- Snapshot saving: Captures entry/exit images
- Future: License plate integration
"""

import time
import threading
import logging
import os
from enum import Enum
from datetime import datetime
from dotenv import load_dotenv
from utils.redis_client import RedisClient
from database.db_manager import DatabaseManager
from services.storage_manager import StorageManager

load_dotenv()
logger = logging.getLogger(__name__)


class BayState(Enum):
    """Bay occupancy states."""
    EMPTY = "empty"
    ENTERING = "entering"
    OCCUPIED = "occupied"
    EXITING = "exiting"


class BayOccupancyTracker:
    """
    Tracks occupancy state for a single bay.
    Implements state machine with patience timers.
    """
    
    def __init__(self, bay_id, bay_name, db_manager, storage_manager, redis_client):
        """
        Initialize bay occupancy tracker.
        
        Args:
            bay_id (int): Bay identifier
            bay_name (str): Bay name for logging
            db_manager (DatabaseManager): Database manager instance
            storage_manager (StorageManager): Storage manager instance
            redis_client (RedisClient): Redis client instance for plate detection triggers
        """
        self.bay_id = bay_id
        self.bay_name = bay_name
        self.db_manager = db_manager
        self.storage_manager = storage_manager
        self.redis_client = redis_client
        
        # Configuration
        self.entry_patience = int(os.getenv('ENTRY_PATIENCE_SECONDS', 5))
        self.exit_patience = int(os.getenv('EXIT_PATIENCE_SECONDS', 15))
        
        # License plate detection enabled?
        self.plate_detection_enabled = os.getenv('ENABLE_PLATE_DETECTION', 'false').lower() == 'true'
        self.exit_plate_detection_enabled = os.getenv('ENABLE_EXIT_PLATE_DETECTION', 'false').lower() == 'true'
        
        # Anti-flickering: Require N consecutive "no detection" frames before starting exit
        # This prevents brief detection losses from triggering premature exits
        self.min_consecutive_no_detections = int(os.getenv('MIN_CONSECUTIVE_NO_DETECTIONS_FOR_EXIT', 5))
        
        # State
        self.state = BayState.EMPTY
        self.patience_start_time = None
        self.consecutive_detections = 0
        self.consecutive_no_detections = 0
        
        # Session tracking
        self.current_session_id = None
        self.entry_frame = None  # Store frame for snapshot
        self.exit_frame = None
        
        # Startup detection tracking
        self.startup_detections = 0
        self.startup_check_complete = False
        
        logger.info(f"BayOccupancyTracker initialized for Bay {bay_id} ({bay_name})")
    
    def process_detection(self, detected, frame, timestamp, confidence=None):
        """
        Process a detection result and update state machine.
        
        Args:
            detected (bool): Whether a car was detected
            frame (np.ndarray): Current frame (for snapshots)
            timestamp (float): Detection timestamp
            confidence (float, optional): Detection confidence
        """
        if detected:
            self._handle_car_detected(frame, timestamp, confidence)
        else:
            self._handle_no_car(frame, timestamp)
    
    def _handle_car_detected(self, frame, timestamp, confidence):
        """Handle case when car is detected."""
        
        # STARTUP DETECTION: Check if car was already present when system started
        if not self.startup_check_complete:
            self.startup_detections += 1
            
            # Wait for 3 seconds of continuous detection before confirming pre-existing car
            if self.startup_detections <= 10:  # ~3 seconds at 3 FPS
                # Still in startup check period
                if self.startup_detections == 1:
                    # First detection during startup
                    logger.info(f"Bay {self.bay_id}: Startup check - car detected, "
                               f"verifying for 3 seconds...")
                    self.patience_start_time = time.time()
                
                # Check if 3 seconds have passed
                if self.patience_start_time and (time.time() - self.patience_start_time >= 3.0):
                    # Car has been present for 3 seconds - it's a pre-existing car
                    logger.info(f"Bay {self.bay_id}: Startup detection confirmed - "
                               f"car was already present, creating session")
                    
                    # Mark as occupied and create session
                    self.state = BayState.OCCUPIED
                    self.startup_check_complete = True
                    
                    # Save entry snapshot
                    entry_snap_path = self.storage_manager.save_entry_snapshot(
                        bay_id=self.bay_id,
                        frame=frame
                    )
                    
                    # Create database session with current time as entry
                    session_id = self.db_manager.insert_occupancy_entry(
                        bay_id=self.bay_id,
                        entry_snap_path=entry_snap_path
                    )
                    
                    if session_id:
                        self.current_session_id = session_id
                        logger.info(f"Bay {self.bay_id}: Created session {session_id} "
                                   f"for pre-existing car (entry time = system start)")
                        
                        # Trigger license plate detection for startup car too!
                        if self.plate_detection_enabled:
                            self._trigger_plate_detection(session_id, timestamp)
                    else:
                        logger.error(f"Bay {self.bay_id}: Failed to create session for pre-existing car")
                    
                    return
                else:
                    # Still waiting for 3 seconds to pass
                    return
            else:
                # More than 10 detections - startup check complete, treat as normal entry
                self.startup_check_complete = True
                logger.info(f"Bay {self.bay_id}: Startup check complete, treating as new entry")
        
        if self.state == BayState.EMPTY:
            # Transition to ENTERING state
            self.state = BayState.ENTERING
            self.patience_start_time = time.time()
            self.consecutive_detections = 1
            self.consecutive_no_detections = 0
            self.entry_frame = frame.copy()  # Store for snapshot
            
            logger.info(f"Bay {self.bay_id}: Car detected, entering patience mode "
                       f"({self.entry_patience}s)")
        
        elif self.state == BayState.ENTERING:
            # Continue patience countdown
            self.consecutive_detections += 1
            elapsed = time.time() - self.patience_start_time
            
            if elapsed >= self.entry_patience:
                # Patience met, confirm entry
                self._confirm_entry(frame, timestamp)
            else:
                logger.debug(f"Bay {self.bay_id}: Entry patience {elapsed:.1f}/{self.entry_patience}s")
        
        elif self.state == BayState.OCCUPIED:
            # Car still present, all good
            self.consecutive_no_detections = 0
            pass
        
        elif self.state == BayState.EXITING:
            # Car detected again during exit patience, cancel exit
            logger.info(f"Bay {self.bay_id}: Car detected again, canceling exit")
            self.state = BayState.OCCUPIED
            self.patience_start_time = None
            self.consecutive_no_detections = 0
            self.exit_frame = None
    
    def _handle_no_car(self, frame, timestamp):
        """Handle case when no car is detected."""
        
        # STARTUP DETECTION: Mark startup check as complete if no car detected
        if not self.startup_check_complete:
            self.startup_detections += 1
            if self.startup_detections >= 5:
                self.startup_check_complete = True
                logger.info(f"Bay {self.bay_id}: Startup check complete - bay is empty")
        
        if self.state == BayState.EMPTY:
            # Already empty, nothing to do
            pass
        
        elif self.state == BayState.ENTERING:
            # Lost detection during entry patience, reset
            logger.info(f"Bay {self.bay_id}: Lost detection during entry, resetting to EMPTY")
            self.state = BayState.EMPTY
            self.patience_start_time = None
            self.consecutive_detections = 0
            self.entry_frame = None
        
        elif self.state == BayState.OCCUPIED:
            # Increment consecutive no-detection counter
            self.consecutive_no_detections += 1
            
            # Only start exit patience after MIN consecutive no-detections
            # This prevents brief flickering from triggering false exits
            if self.consecutive_no_detections >= self.min_consecutive_no_detections:
                if self.consecutive_no_detections == self.min_consecutive_no_detections:
                    # First time threshold met - transition to EXITING
                    logger.info(f"Bay {self.bay_id}: {self.min_consecutive_no_detections} consecutive "
                               f"no-detections, starting exit patience ({self.exit_patience}s)")
                    self.state = BayState.EXITING
                    self.patience_start_time = time.time()
                    self.exit_frame = frame.copy()  # Store for snapshot
                    
                    # Trigger exit plate detection IMMEDIATELY (if enabled)
                    # This captures frames from BEFORE car started exiting
                    if self.exit_plate_detection_enabled and self.current_session_id:
                        self._trigger_exit_plate_detection(
                            session_id=self.current_session_id,
                            exit_start_timestamp=time.time()
                        )
            else:
                # Still below threshold - just log
                logger.debug(f"Bay {self.bay_id}: No detection {self.consecutive_no_detections}/"
                           f"{self.min_consecutive_no_detections} (flickering protection)")
        
        elif self.state == BayState.EXITING:
            # Continue patience countdown
            self.consecutive_no_detections += 1
            elapsed = time.time() - self.patience_start_time
            
            if elapsed >= self.exit_patience:
                # Patience met, confirm exit
                self._confirm_exit(frame, timestamp)
            else:
                logger.debug(f"Bay {self.bay_id}: Exit patience {elapsed:.1f}/{self.exit_patience}s")
    
    def _confirm_entry(self, frame, timestamp):
        """
        Confirm car entry and create database session.
        
        Args:
            frame (np.ndarray): Current frame
            timestamp (float): Timestamp
        """
        logger.info(f"Bay {self.bay_id}: ENTRY CONFIRMED")
        
        # Save entry snapshot
        entry_snap_path = self.storage_manager.save_entry_snapshot(
            bay_id=self.bay_id,
            frame=self.entry_frame if self.entry_frame is not None else frame
        )
        
        # Create database session
        session_id = self.db_manager.insert_occupancy_entry(
            bay_id=self.bay_id,
            entry_snap_path=entry_snap_path
        )
        
        if session_id:
            self.current_session_id = session_id
            logger.info(f"Bay {self.bay_id}: Created session {session_id}")
            
            # Trigger license plate detection
            if self.plate_detection_enabled:
                self._trigger_plate_detection(session_id, timestamp)
        else:
            logger.error(f"Bay {self.bay_id}: Failed to create database session")
        
        # Transition to OCCUPIED
        self.state = BayState.OCCUPIED
        self.patience_start_time = None
        self.entry_frame = None
    
    def _trigger_plate_detection(self, session_id, entry_timestamp):
        """
        Trigger license plate detection for this bay.
        Publishes trigger to Redis queue for async processing by PlateWorkers.
        
        INTELLIGENT TIMING: Includes patience_start_time so plate worker can collect
        frames from when car was FIRST detected (not arbitrary history count).
        
        Args:
            session_id (int): Database session ID
            entry_timestamp (float): Entry confirmation timestamp
        """
        try:
            plate_queue = 'plate:detection:queue'
            trigger_data = {
                b'bay_id': str(self.bay_id).encode(),
                b'session_id': str(session_id).encode(),
                b'entry_timestamp': str(entry_timestamp).encode(),
                b'patience_start_time': str(self.patience_start_time).encode()  # When car was FIRST detected
            }
            
            # Add to Redis stream queue
            self.redis_client.client.xadd(
                plate_queue,
                trigger_data,
                maxlen=100  # Keep last 100 triggers
            )
            
            logger.info(f"Bay {self.bay_id}: Triggered plate detection for session {session_id} "
                       f"(car detected from {self.patience_start_time:.2f} to {entry_timestamp:.2f})")
            
        except Exception as e:
            logger.error(f"Bay {self.bay_id}: Failed to trigger plate detection: {e}")

    def _trigger_exit_plate_detection(self, session_id, exit_start_timestamp):
        """
        Trigger exit plate detection for verification/fallback.
        
        TIMING: Triggered when exit patience STARTS (after 5 no-detections).
        This allows analyzing frames from BEFORE the car started leaving.
        
        Args:
            session_id (int): Database session ID
            exit_start_timestamp (float): When exit patience started
        """
        try:
            plate_queue = 'plate:detection:queue'
            trigger_data = {
                b'bay_id': str(self.bay_id).encode(),
                b'session_id': str(session_id).encode(),
                b'exit_start_timestamp': str(exit_start_timestamp).encode(),
                b'detection_type': b'exit'  # Mark as exit detection
            }
            
            # Add to Redis stream queue
            self.redis_client.client.xadd(
                plate_queue,
                trigger_data,
                maxlen=100
            )
            
            logger.info(f"Bay {self.bay_id}: Triggered EXIT plate detection for session {session_id} "
                       f"(analyzing frames before exit)")
            
        except Exception as e:
            logger.error(f"Bay {self.bay_id}: Failed to trigger exit plate detection: {e}")
    
    def _confirm_exit(self, frame, timestamp):
        """
        Confirm car exit and update database session.
        
        Args:
            frame (np.ndarray): Current frame
            timestamp (float): Timestamp
        """
        logger.info(f"Bay {self.bay_id}: EXIT CONFIRMED")
        
        # Save exit snapshot
        exit_snap_path = self.storage_manager.save_exit_snapshot(
            bay_id=self.bay_id,
            frame=self.exit_frame if self.exit_frame is not None else frame
        )
        
        # Update database session
        if self.current_session_id:
            success = self.db_manager.update_occupancy_exit(
                session_id=self.current_session_id,
                exit_snap_path=exit_snap_path
            )
            
            if success:
                logger.info(f"Bay {self.bay_id}: Updated session {self.current_session_id} with exit")
            else:
                logger.error(f"Bay {self.bay_id}: Failed to update session {self.current_session_id}")
        else:
            logger.warning(f"Bay {self.bay_id}: No active session to update")
        
        # Transition to EMPTY
        self.state = BayState.EMPTY
        self.patience_start_time = None
        self.current_session_id = None
        self.exit_frame = None
    
    def get_state(self):
        """
        Get current state information.
        
        Returns:
            dict: State information
        """
        return {
            'bay_id': self.bay_id,
            'bay_name': self.bay_name,
            'state': self.state.value,
            'session_id': self.current_session_id,
            'patience_elapsed': time.time() - self.patience_start_time if self.patience_start_time else 0
        }


class OccupancyLogicManager:
    """
    Manages occupancy tracking for all bays.
    Consumes detection results from Redis and updates state machines.
    """
    
    def __init__(self, bay_configs, redis_client, db_manager, storage_manager):
        """
        Initialize occupancy logic manager.
        
        Args:
            bay_configs (list): List of bay configurations
            redis_client (RedisClient): Redis client instance
            db_manager (DatabaseManager): Database manager instance
            storage_manager (StorageManager): Storage manager instance
        """
        self.bay_configs = bay_configs
        self.redis_client = redis_client
        self.db_manager = db_manager
        self.storage_manager = storage_manager
        
        # Create tracker for each bay
        self.trackers = {}
        for config in bay_configs:
            tracker = BayOccupancyTracker(
                bay_id=config['bay_id'],
                bay_name=config['bay_name'],
                db_manager=db_manager,
                storage_manager=storage_manager,
                redis_client=redis_client  # Pass redis_client for plate detection triggers
            )
            self.trackers[config['bay_id']] = tracker
        
        self.running = False
        self.thread = None
        
        logger.info(f"OccupancyLogicManager initialized for {len(self.trackers)} bays")
    
    def start(self):
        """Start the occupancy logic manager."""
        if self.running:
            logger.warning("OccupancyLogicManager is already running")
            return
        
        self.running = True
        self.thread = threading.Thread(target=self._process_loop, daemon=True)
        self.thread.start()
        logger.info("OccupancyLogicManager started")
    
    def stop(self):
        """Stop the occupancy logic manager."""
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)
        
        logger.info("OccupancyLogicManager stopped")
    
    def _process_loop(self):
        """
        Main processing loop.
        Consumes detection results from Redis and updates trackers.
        Optimized to listen to all bay streams simultaneously.
        """
        bay_ids = list(self.trackers.keys())
        if not bay_ids:
            logger.warning("No bays to track, occupancy logic loop idle")
            while self.running:
                time.sleep(1)
            return

        # Prepare stream keys dictionary for xread
        # Key format: bay:{bay_id}:detections -> '$' (only new messages)
        streams_dict = {f"bay:{bay_id}:detections": '$' for bay_id in bay_ids}
        
        while self.running:
            try:
                # Consume detection results from ALL bays simultaneously
                # This removes the latency of checking each bay sequentially
                messages = self.redis_client.client.xread(
                    streams_dict,
                    count=10,  # Process up to 10 messages at a time
                    block=1000  # Block for 1 second waiting for ANY activity
                )
                
                if not messages:
                    continue
                
                # Process all received messages
                for stream, message_list in messages:
                    # Extract bay_id from stream key: "bay:{id}:detections"
                    stream_key = stream.decode()
                    try:
                        bay_id = int(stream_key.split(':')[1])
                    except (IndexError, ValueError):
                        logger.error(f"Invalid stream key format: {stream_key}")
                        continue

                    for message_id, data in message_list:
                        try:
                            detected = data[b'detected'].decode() == 'True'
                            timestamp = float(data[b'timestamp'].decode())
                            confidence = float(data[b'confidence'].decode())
                            
                            # Get corresponding frame from history
                            # (We need the frame for snapshots)
                            history_frames = self.redis_client.get_history_frames(bay_id, count=1)
                            # Unpack tuple: (frame, timestamp, metadata)
                            frame = history_frames[-1][0] if history_frames else None
                            
                            if frame is not None:
                                # Update tracker
                                if bay_id in self.trackers:
                                    tracker = self.trackers[bay_id]
                                    tracker.process_detection(detected, frame, timestamp, confidence)
                        except Exception as e:
                            logger.error(f"Error processing message for bay {bay_id}: {e}")
                            
            except Exception as e:
                logger.error(f"Error in occupancy logic process loop: {e}")
                time.sleep(1)  # Prevent CPU spinning on error
        
        logger.info("Occupancy logic process loop ended")
    
    def get_all_states(self):
        """
        Get state information for all bays.
        
        Returns:
            dict: {bay_id: state_dict}
        """
        return {
            bay_id: tracker.get_state() 
            for bay_id, tracker in self.trackers.items()
        }
