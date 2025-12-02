"""
License Plate Detection Worker for Bay Occupancy System

Processes license plates for cars that have been confirmed in bays.
Triggered by OccupancyLogic when entry is confirmed.

Features:
- Time-window frame collection (10s past + 5s future)
- YOLO plate detection within plate_roi
- Advanced preprocessing (grayscale + threshold)
- EasyOCR text extraction
- Quality scoring for best plate selection
- Async processing via worker pool

Data Flow:
1. OccupancyLogic._confirm_entry() → Publishes to 'plate:detection:queue'
2. PlateWorker consumes queue → Collects 45 frames
3. For each frame: Detect → Preprocess → OCR → Score
4. Select best plate → Update database
"""

import cv2
import numpy as np
from ultralytics import YOLO
import easyocr
import threading
import time
import logging
import os
import re
from dotenv import load_dotenv
from utils.redis_client import RedisClient
from utils.config_loader import get_bay_config_by_id
from database.db_manager import DatabaseManager

load_dotenv()
logger = logging.getLogger(__name__)


class LicensePlateWorker:
    """
    Worker that processes license plate detection requests.
    Analyzes frames from a time window to find the best plate reading.
    """
    
    def __init__(self, worker_id, bay_configs, redis_client, db_manager):
        """
        Initialize license plate worker.
        
        Args:
            worker_id (int): Worker identifier
            bay_configs (list): List of bay configurations (with plate_roi)
            redis_client (RedisClient): Redis client instance
            db_manager (DatabaseManager): Database manager instance
        """
        self.worker_id = worker_id
        self.bay_configs = bay_configs
        self.redis_client = redis_client
        self.db_manager = db_manager
        
        # Configuration
        self.model_path = os.getenv('PLATE_MODEL_PATH', 'models/license_plate_detector.pt')
        self.confidence_threshold = float(os.getenv('PLATE_DETECTION_CONFIDENCE', 0.30))
        self.plate_class_id = int(os.getenv('PLATE_CLASS_ID', 0))  # Class ID for plates
        
        # Intelligent time-based frame collection (aligned with detection timeline)
        self.target_fps = int(os.getenv('TARGET_FPS', 3))
        self.future_collection_seconds = float(os.getenv('PLATE_FUTURE_COLLECTION_SECONDS', 3))
        
        self.ocr_language = os.getenv('PLATE_OCR_LANGUAGE', 'en')
        self.min_text_length = int(os.getenv('PLATE_MIN_TEXT_LENGTH', 4))
        self.max_text_length = int(os.getenv('PLATE_MAX_TEXT_LENGTH', 10))
        self.ocr_threshold = float(os.getenv('PLATE_OCR_CONFIDENCE_THRESHOLD', 0.35))
        
        # Advanced preprocessing settings
        self.upscale_target_height = int(os.getenv('PLATE_UPSCALE_TARGET_HEIGHT', 300))
        self.upscale_method = os.getenv('PLATE_UPSCALE_METHOD', 'lanczos4')
        self.plate_crop_expansion = float(os.getenv('PLATE_CROP_EXPANSION', 0.30))
        
        # Perspective correction
        self.enable_perspective_correction = os.getenv('ENABLE_PERSPECTIVE_CORRECTION', 'true').lower() == 'true'
        
        # Motion blur reduction
        self.enable_blur_reduction = os.getenv('ENABLE_BLUR_REDUCTION', 'true').lower() == 'true'
        self.blur_reduction_strength = float(os.getenv('BLUR_REDUCTION_STRENGTH', 1.8))
        
        # Adaptive CLAHE settings
        self.clahe_min_tile_size = int(os.getenv('CLAHE_MIN_TILE_SIZE', 4))
        self.clahe_max_tile_size = int(os.getenv('CLAHE_MAX_TILE_SIZE', 8))
        
        # Frame quality selection
        self.enable_quality_filter = os.getenv('ENABLE_FRAME_QUALITY_FILTER', 'true').lower() == 'true'
        self.quality_top_n = int(os.getenv('FRAME_QUALITY_TOP_N', 15))
        self.min_blur_score = float(os.getenv('FRAME_MIN_BLUR_SCORE', 50))
        
        # Consensus voting
        self.enable_consensus = os.getenv('ENABLE_CONSENSUS_VOTING', 'true').lower() == 'true'
        self.consensus_min_frames = int(os.getenv('CONSENSUS_MIN_FRAMES', 3))
        self.consensus_boost = float(os.getenv('CONSENSUS_SCORE_BOOST', 1.15))
        
        # Advanced EasyOCR settings
        self.easyocr_mag_ratio = float(os.getenv('EASYOCR_MAG_RATIO', 2.0))
        self.easyocr_canvas_size = int(os.getenv('EASYOCR_CANVAS_SIZE', 3840))
        self.easyocr_text_threshold = float(os.getenv('EASYOCR_TEXT_THRESHOLD', 0.6))
        self.easyocr_low_text = float(os.getenv('EASYOCR_LOW_TEXT', 0.3))
        self.easyocr_link_threshold = float(os.getenv('EASYOCR_LINK_THRESHOLD', 0.3))
        self.easyocr_decoder = os.getenv('EASYOCR_DECODER', 'beamsearch')
        self.easyocr_beam_width = int(os.getenv('EASYOCR_BEAM_WIDTH', 5))
        
        self.save_snapshots = os.getenv('SAVE_PLATE_SNAPSHOTS', 'true').lower() == 'true'
        self.snapshot_dir = os.getenv('PLATE_SNAPSHOT_DIR', 'storage/plates')
        
        self.running = False
        self.thread = None
        self.model = None
        self.ocr_reader = None
        
        # Bay ID to config mapping
        self.bay_config_map = {config['bay_id']: config for config in bay_configs}
        
        # Statistics
        self.plates_processed = 0
        self.plates_detected = 0
        self.ocr_successes = 0
        
        logger.info(f"LicensePlateWorker {worker_id} initialized")

    
    def _load_models(self):
        """
        Load YOLO plate detection model and EasyOCR reader.
        
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            logger.info(f"Worker {self.worker_id}: Loading plate detection model from {self.model_path}")
            
            # Load YOLO model
            import ultralytics
            logger.info(f"Worker {self.worker_id}: Ultralytics version: {ultralytics.__version__}")
            self.model = YOLO(self.model_path)
            logger.info(f"Worker {self.worker_id}: Model device: {self.model.device}")
            self.model.fuse()  # Optimize model
            
            logger.info(f"Worker {self.worker_id}: Loading EasyOCR reader (language: {self.ocr_language})")
            
            # Initialize EasyOCR reader
            # gpu=True for faster processing if CUDA available
            self.ocr_reader = easyocr.Reader(
                [self.ocr_language],
                gpu=True,
                verbose=False
            )
            
            logger.info(f"Worker {self.worker_id}: Models loaded successfully")
            return True
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error loading models: {e}")
            return False
    
    def start(self):
        """Start the plate worker thread."""
        if self.running:
            logger.warning(f"PlateWorker {self.worker_id} is already running")
            return
        
        # Load models
        if not self._load_models():
            logger.error(f"PlateWorker {self.worker_id}: Failed to load models, cannot start")
            return
        
        self.running = True
        self.thread = threading.Thread(target=self._process_loop, daemon=True)
        self.thread.start()
        logger.info(f"PlateWorker {self.worker_id} started")
    
    def stop(self):
        """Stop the plate worker thread."""
        self.running = False
        if self.thread:
            self.thread.join(timeout=10)
        
        logger.info(f"PlateWorker {self.worker_id} stopped. "
                   f"Stats: {self.plates_processed} requests, "
                   f"{self.plates_detected} plates detected, "
                   f"{self.ocr_successes} OCR successes")
    
    def _collect_frames(self, bay_id, patience_start_time, entry_timestamp):
        """
        Collect frames using INTELLIGENT TIME-BASED approach aligned with detection.
        
        NEW SMART APPROACH:
        - Past frames: From when car was FIRST detected (patience_start_time)
        - Future frames: Additional buffer time after entry confirmation
        - ALL frames are guaranteed to have car bbox (car was detected during this period!)
        
        Args:
            bay_id (int): Bay identifier
            patience_start_time (float): When car was first detected (start of entry patience)
            entry_timestamp (float): Entry confirmation timestamp (end of entry patience)
            
        Returns:
            list: List of (frame, timestamp, metadata) tuples
        """
        try:
            all_frames = []
            
            # Calculate time window: patience period + future buffer
            detection_duration = entry_timestamp - patience_start_time
            future_cutoff_time = entry_timestamp + self.future_collection_seconds
            
            logger.info(f"Worker {self.worker_id}: Intelligent frame collection for bay {bay_id}")
            logger.info(f"  Detection period: {detection_duration:.2f}s (from {patience_start_time:.2f} to {entry_timestamp:.2f})")
            logger.info(f"  Future buffer: {self.future_collection_seconds:.2f}s (until {future_cutoff_time:.2f})")
            
            # 1. Collect frames from HISTORY (patience period)
            # These are frames from when car was first detected until entry confirmation
            logger.debug(f"Worker {self.worker_id}: Collecting history frames from detection period")
            history_frames = self.redis_client.get_history_frames(bay_id, count=None)  # Get all
            
            if history_frames:
                # Filter to only frames within the detection window
                for frame, timestamp, metadata in history_frames:
                    if patience_start_time <= timestamp <= entry_timestamp:
                        all_frames.append((frame, timestamp, metadata))
                
                logger.info(f"Worker {self.worker_id}: Collected {len(all_frames)} frames from detection period")
            else:
                logger.warning(f"Worker {self.worker_id}: No history frames available for bay {bay_id}")
            
            # 2. Collect FUTURE frames (buffer after entry confirmation)
            # Capture car settling into final parking position
            logger.debug(f"Worker {self.worker_id}: Collecting future frames ({self.future_collection_seconds}s buffer)")
            
            future_count = 0
            max_wait_time = self.future_collection_seconds + 2.0  # +2s safety margin
            start_time = time.time()
            
            while (time.time() - start_time) < max_wait_time:
                # Check if we've collected enough time
                if all_frames and all_frames[-1][1] >= future_cutoff_time:
                    logger.debug(f"Worker {self.worker_id}: Reached future cutoff time, stopping collection")
                    break
                
                # Read one frame at a time from live stream
                frames = self.redis_client.consume_frames(
                    bay_id=bay_id,
                    block_ms=500,  # Wait up to 500ms for each frame
                    count=1
                )
                
                if frames:
                    message_id, frame, timestamp, metadata = frames[0]
                    # Only include frames AFTER entry and BEFORE cutoff
                    if entry_timestamp < timestamp <= future_cutoff_time:
                        all_frames.append((frame, timestamp, metadata))
                        future_count += 1
            
            logger.info(f"Worker {self.worker_id}: Collected {future_count} future buffer frames")
            logger.info(f"Worker {self.worker_id}: TOTAL frames collected: {len(all_frames)} "
                       f"(spanning {all_frames[-1][1] - all_frames[0][1]:.2f}s)" if all_frames else "No frames collected")
            
            return all_frames
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error collecting frames for bay {bay_id}: {e}")
            return []
    
    def _order_points(self, pts):
        """
        Order points in clockwise order starting from top-left.
        Used for perspective transform.
        
        Args:
            pts (np.ndarray): 4 corner points
            
        Returns:
            np.ndarray: Ordered points [top-left, top-right, bottom-right, bottom-left]
        """
        rect = np.zeros((4, 2), dtype=np.float32)
        
        # Sum and difference to find corners
        s = pts.sum(axis=1)
        diff = np.diff(pts, axis=1)
        
        rect[0] = pts[np.argmin(s)]      # Top-left (smallest sum)
        rect[2] = pts[np.argmax(s)]      # Bottom-right (largest sum)
        rect[1] = pts[np.argmin(diff)]   # Top-right (smallest diff)
        rect[3] = pts[np.argmax(diff)]   # Bottom-left (largest diff)
        
        return rect
    
    def _correct_perspective(self, plate_crop):
        """
        Correct perspective distortion on license plate.
        Uses contour detection to find plate quadrilateral and warp to rectangle.
        Essential for fisheye/angled cameras.
        
        Args:
            plate_crop (np.ndarray): Cropped plate image
            
        Returns:
            np.ndarray: Perspective-corrected image
        """
        try:
            if not self.enable_perspective_correction:
                return plate_crop
            
            # Convert to grayscale for processing
            if len(plate_crop.shape) == 3:
                gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY)
            else:
                gray = plate_crop
            
            # Edge detection with adaptive thresholding
            edges = cv2.Canny(gray, 50, 150, apertureSize=3)
            
            # Find contours
            contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            
            if not contours:
                return plate_crop  # Fallback to original
            
            # Find largest contour (likely the plate boundary)
            largest_contour = max(contours, key=cv2.contourArea)
            
            # Approximate to polygon
            epsilon = 0.02 * cv2.arcLength(largest_contour, True)
            approx = cv2.approxPolyDP(largest_contour, epsilon, True)
            
            # If we found a quadrilateral, apply perspective transform
            if len(approx) == 4:
                # Get corners
                pts = approx.reshape(4, 2).astype(np.float32)
                
                # Order points: top-left, top-right, bottom-right, bottom-left
                rect = self._order_points(pts)
                
                # Calculate destination dimensions
                width = int(max(
                    np.linalg.norm(rect[0] - rect[1]),
                    np.linalg.norm(rect[2] - rect[3])
                ))
                height = int(max(
                    np.linalg.norm(rect[0] - rect[3]),
                    np.linalg.norm(rect[1] - rect[2])
                ))
                
                # Ensure reasonable dimensions
                if width < 10 or height < 10:
                    return plate_crop
                
                # Destination points (perfect rectangle)
                dst = np.array([
                    [0, 0],
                    [width - 1, 0],
                    [width - 1, height - 1],
                    [0, height - 1]
                ], dtype=np.float32)
                
                # Compute perspective transform matrix
                M = cv2.getPerspectiveTransform(rect, dst)
                
                # Apply warp
                warped = cv2.warpPerspective(plate_crop, M, (width, height))
                
                logger.debug(f"Worker {self.worker_id}: Perspective corrected: {plate_crop.shape} → {warped.shape}")
                return warped
            
            return plate_crop  # Fallback if not quadrilateral
            
        except Exception as e:
            logger.debug(f"Worker {self.worker_id}: Perspective correction failed: {e}")
            return plate_crop  # Fallback on error
    
    def _calculate_blur_score(self, image):
        """
        Calculate blur score using Laplacian variance.
        Higher score = sharper image.
        
        Args:
            image (np.ndarray): Input image
            
        Returns:
            float: Blur score (higher is sharper)
        """
        try:
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image
            
            # Calculate Laplacian variance (measure of edge sharpness)
            laplacian_var = cv2.Laplacian(gray, cv2.CV_64F).var()
            return laplacian_var
            
        except Exception as e:
            logger.debug(f"Worker {self.worker_id}: Blur score calculation failed: {e}")
            return 0.0
    
    def _select_sharp_frames(self, frames, top_n=None):
        """
        Select only the sharpest frames for OCR analysis.
        This reduces processing time and improves accuracy.
        
        Args:
            frames (list): List of (frame, timestamp, metadata) tuples
            top_n (int, optional): Number of top frames to select
            
        Returns:
            list: Selected sharp frames
        """
        try:
            if not self.enable_quality_filter:
                return frames
            
            if not frames:
                return frames
            
            if top_n is None:
                top_n = self.quality_top_n
            
            # Calculate blur score for each frame
            frame_scores = []
            for idx, (frame, timestamp, metadata) in enumerate(frames):
                if metadata and 'car_bbox' in metadata:
                    # Extract car crop to measure sharpness
                    car_bbox = metadata['car_bbox']
                    x1, y1, x2, y2 = [int(c) for c in car_bbox]
                    
                    # Ensure valid bbox
                    h, w = frame.shape[:2]
                    x1, y1 = max(0, x1), max(0, y1)
                    x2, y2 = min(w, x2), min(h, y2)
                    
                    if x2 > x1 and y2 > y1:
                        car_crop = frame[y1:y2, x1:x2]
                        blur_score = self._calculate_blur_score(car_crop)
                        
                        # Apply minimum threshold
                        if blur_score >= self.min_blur_score:
                            frame_scores.append((idx, blur_score, frame, timestamp, metadata))
                else:
                    # No car bbox - still include but with low score
                    blur_score = self._calculate_blur_score(frame)
                    if blur_score >= self.min_blur_score:
                        frame_scores.append((idx, blur_score, frame, timestamp, metadata))
            
            if not frame_scores:
                logger.warning(f"Worker {self.worker_id}: All frames below blur threshold, using original set")
                return frames
            
            # Sort by blur score (descending - higher is sharper)
            frame_scores.sort(key=lambda x: x[1], reverse=True)
            
            # Take top N sharpest frames
            selected = [(f[2], f[3], f[4]) for f in frame_scores[:top_n]]
            
            logger.info(f"Worker {self.worker_id}: Selected {len(selected)} sharpest frames from {len(frames)}")
            logger.debug(f"  Blur scores range: {frame_scores[-1][1]:.1f} to {frame_scores[0][1]:.1f}")
            
            return selected
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Frame selection failed: {e}")
            return frames  # Fallback to all frames
    
    def _reduce_motion_blur(self, image):
        """
        Reduce motion blur using unsharp masking.
        Enhances edges while reducing noise.
        
        Args:
            image (np.ndarray): Input image
            
        Returns:
            np.ndarray: Sharpened image
        """
        try:
            if not self.enable_blur_reduction:
                return image
            
            # Apply Gaussian blur
            gaussian = cv2.GaussianBlur(image, (0, 0), 2.0)
            
            # Unsharp mask: original + (original - blurred) * strength
            unsharp = cv2.addWeighted(image, 1.0 + self.blur_reduction_strength, 
                                     gaussian, -self.blur_reduction_strength, 0)
            
            return unsharp
            
        except Exception as e:
            logger.debug(f"Worker {self.worker_id}: Blur reduction failed: {e}")
            return image  # Fallback
    
    def _upscale_plate(self, plate_crop):
        """
        Intelligent upscaling using configurable interpolation method.
        
        Args:
            plate_crop (np.ndarray): Cropped plate image
            
        Returns:
            np.ndarray: Upscaled image
        """
        try:
            h, w = plate_crop.shape[:2]
            
            if h < self.upscale_target_height:
                scale = self.upscale_target_height / h
                
                # Select interpolation method
                if self.upscale_method == 'lanczos4':
                    interp = cv2.INTER_LANCZOS4
                elif self.upscale_method == 'cubic':
                    interp = cv2.INTER_CUBIC
                elif self.upscale_method == 'linear':
                    interp = cv2.INTER_LINEAR
                else:
                    interp = cv2.INTER_LANCZOS4  # Default
                
                logger.debug(f"Worker {self.worker_id}: Upscaling plate from {h}px to {self.upscale_target_height}px "
                           f"(x{scale:.2f}) using {self.upscale_method}")
                
                upscaled = cv2.resize(plate_crop, None, fx=scale, fy=scale, interpolation=interp)
                
                # Optional: Apply edge-preserving filter after upscaling
                # This sharpens edges while reducing noise
                try:
                    upscaled = cv2.edgePreservingFilter(upscaled, flags=1, sigma_s=60, sigma_r=0.4)
                except Exception:
                    pass  # Not critical if this fails
                
                return upscaled
            
            return plate_crop
            
        except Exception as e:
            logger.debug(f"Worker {self.worker_id}: Upscaling failed: {e}")
            return plate_crop  # Fallback
    
    def _preprocess_plate(self, plate_crop):
        """
        Preprocess license plate crop for better OCR accuracy.
        SIMPLIFIED Pipeline: Perspective Correction (if enabled) → Upscaling → Blur Reduction (if enabled) → 
                           Grayscale → GENTLE CLAHE → Light Denoising → Padding
        
        Args:
            plate_crop (np.ndarray): Cropped plate image (BGR)
            
        Returns:
            np.ndarray: Preprocessed image ready for OCR
        """
        try:
            # STEP 1: Correct perspective distortion (if enabled)
            # This straightens plates from fisheye/angled cameras
            plate_crop = self._correct_perspective(plate_crop)
            
            # STEP 2: Upscale if plate is too small (OCR needs larger images)
            # Uses intelligent interpolation (Lanczos4 for best quality)
            plate_crop = self._upscale_plate(plate_crop)
            
            # STEP 3: Reduce motion blur (if enabled)
            # Sharpens blurred frames from moving vehicles
            plate_crop = self._reduce_motion_blur(plate_crop)
            
            # STEP 4: Convert to grayscale
            gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY)
            
            # STEP 5: Apply GENTLE CLAHE (Contrast Limited Adaptive Histogram Equalization)
            # Reduced intensity to avoid over-processing and losing detail
            h, w = gray.shape
            tile_size = max(self.clahe_min_tile_size, 
                          min(self.clahe_max_tile_size, h // 20))
            
            # REDUCED clipLimit from 2.0 to 1.5 for gentler contrast enhancement
            clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(tile_size, tile_size))
            gray = clahe.apply(gray)
            
            # STEP 6: REMOVED aggressive sharpening kernel (was over-sharpening)
            # The blur reduction step (if enabled) already handles sharpening
            
            # STEP 7: Light bilateral filter for gentle denoising
            # REDUCED strength (75, 75 -> 40, 40) to preserve more detail
            gray = cv2.bilateralFilter(gray, 5, 40, 40)
            
            # STEP 8: Add white padding (helps OCR if text touches border)
            gray = cv2.copyMakeBorder(gray, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
            
            return gray
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error preprocessing plate: {e}")
            return plate_crop
    
    def _correct_plate_text(self, text):
        """
        Apply heuristic corrections to plate text based on common OCR errors.
        
        DISABLED: Hard-coded position-based rules were too restrictive and assumed specific formats.
        Instead, we rely on:
        1. EasyOCR's built-in accuracy
        2. Multiple OCR passes with different preprocessing
        3. Consensus voting across frames
        
        This approach is more flexible and works with any plate format.
        
        Args:
            text (str): Raw OCR text
            
        Returns:
            str: Corrected text (currently returns unchanged text)
        """
        if not text:
            return text
        
        # DISABLED: Position-based corrections
        # These assumed LLL-NNN format which may not apply to all regions
        # Example: "ADQ 988", "ABC 123", etc.
        # 
        # If your region has a specific standardized format, you can:
        # 1. Configure format via .env (e.g., PLATE_FORMAT=LLL-NNN)
        # 2. Enable format-specific corrections here
        # 
        # For now, we trust OCR + consensus voting to get accurate results
        
        # Only apply universal corrections (if any)
        # Currently: Just return the raw text
        
        return text
    
    def _extract_text(self, plate_image):
        """
        Extract text from license plate using EasyOCR.
        Uses ENHANCED multi-pass strategy - tries ALL preprocessing methods
        and selects the best result (highest confidence).
        
        Args:
            plate_image (np.ndarray): Preprocessed plate image (grayscale)
            
        Returns:
            tuple: (text, confidence) or (None, 0.0) if failed
        """
        try:
            # Storage for ALL results from all passes
            all_candidates = []
            
            # Helper to run OCR on an image with enhanced parameters
            def run_ocr_on_image(img, pass_name="Unknown"):
                # Build EasyOCR parameters based on decoder type
                ocr_params = {
                    'detail': 1,
                    'paragraph': False,
                    'mag_ratio': self.easyocr_mag_ratio,
                    'canvas_size': self.easyocr_canvas_size,
                    'text_threshold': self.easyocr_text_threshold,
                    'low_text': self.easyocr_low_text,
                    'link_threshold': self.easyocr_link_threshold,
                    'width_ths': 0.7,
                    'height_ths': 0.7
                }
                
                # Add decoder-specific parameters
                if self.easyocr_decoder == 'beamsearch':
                    ocr_params['decoder'] = 'beamsearch'
                    ocr_params['beamWidth'] = self.easyocr_beam_width
                else:
                    ocr_params['decoder'] = 'greedy'
                
                results = self.ocr_reader.readtext(img, **ocr_params)
                
                # ENHANCED LOGGING: Show ALL detections before filtering
                if results:
                    logger.debug(f"Worker {self.worker_id}: {pass_name} - EasyOCR found {len(results)} detection(s):")
                    for bbox, text, conf in results:
                        status = '✓ ACCEPTED' if conf >= self.ocr_threshold else f'✗ REJECTED (conf {conf:.3f} < threshold {self.ocr_threshold})'
                        logger.debug(f"  Raw: '{text}' (conf: {conf:.3f}) {status}")
                else:
                    logger.debug(f"Worker {self.worker_id}: {pass_name} - EasyOCR found NO detections")
                    return None, 0.0
                
                texts, confs = [], []
                for bbox, text, conf in results:
                    if conf >= self.ocr_threshold:
                        cleaned = re.sub(r'[^A-Z0-9]', '', text.upper())
                        if cleaned:
                            texts.append(cleaned)
                            confs.append(conf)
                
                if not texts: return None, 0.0
                return ''.join(texts), sum(confs) / len(confs)

            # Pass 1: Try on the input image (grayscale with padding)
            text, conf = run_ocr_on_image(plate_image, "Pass 1: Grayscale+Padding")
            if text and len(text) >= self.min_text_length:
                all_candidates.append((text, conf, "Grayscale+Padding"))
                logger.debug(f"Worker {self.worker_id}: Pass 1 found: '{text}' ({conf:.2f})")
            
            # Pass 2: Try thresholding (Otsu's binarization)
            # Good for high contrast plates - proved effective in testing
            try:
                # Ensure image is grayscale for thresholding
                if len(plate_image.shape) == 3:
                    gray_for_thresh = cv2.cvtColor(plate_image, cv2.COLOR_BGR2GRAY)
                else:
                    gray_for_thresh = plate_image
                    
                _, thresh = cv2.threshold(gray_for_thresh, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                text, conf = run_ocr_on_image(thresh, "Pass 2: Otsu Threshold")
                if text and len(text) >= self.min_text_length:
                    all_candidates.append((text, conf, "Otsu Threshold"))
                    logger.debug(f"Worker {self.worker_id}: Pass 2 found: '{text}' ({conf:.2f})")
            except Exception as e:
                logger.debug(f"Worker {self.worker_id}: Pass 2 failed: {e}")

            # Pass 3: Try inverted thresholding (white text on black)
            # Effective for certain plate types - best method in our testing
            try:
                _, thresh_inv = cv2.threshold(gray_for_thresh, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
                text, conf = run_ocr_on_image(thresh_inv, "Pass 3: Inverted Otsu")
                if text and len(text) >= self.min_text_length:
                    all_candidates.append((text, conf, "Inverted Otsu"))
                    logger.debug(f"Worker {self.worker_id}: Pass 3 found: '{text}' ({conf:.2f})")
            except Exception as e:
                logger.debug(f"Worker {self.worker_id}: Pass 3 failed: {e}")

            # Pass 4: Adaptive Thresholding (Good for uneven lighting)
            try:
                thresh_adapt = cv2.adaptiveThreshold(
                    gray_for_thresh, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, 
                    cv2.THRESH_BINARY, 11, 2
                )
                text, conf = run_ocr_on_image(thresh_adapt, "Pass 4: Adaptive Threshold")
                if text and len(text) >= self.min_text_length:
                    all_candidates.append((text, conf, "Adaptive Threshold"))
                    logger.debug(f"Worker {self.worker_id}: Pass 4 found: '{text}' ({conf:.2f})")
            except Exception as e:
                logger.debug(f"Worker {self.worker_id}: Pass 4 failed: {e}")
            
            # Select BEST result from all passes
            if all_candidates:
                # Sort by confidence (descending)
                all_candidates.sort(key=lambda x: x[1], reverse=True)
                best_text, best_conf, best_method = all_candidates[0]
                
                # Apply correction to best result
                best_text = self._correct_plate_text(best_text)
                
                logger.info(f"Worker {self.worker_id}: OCR SUCCESS via {best_method}: '{best_text}' ({best_conf:.2f})")
                if len(all_candidates) > 1:
                    logger.debug(f"Worker {self.worker_id}: Other candidates: {[(t, f'{c:.2f}', m) for t, c, m in all_candidates[1:]]}")
                
                return best_text, best_conf
            
            logger.info(f"Worker {self.worker_id}: OCR failed after 4 passes - no valid results")
            return None, 0.0
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error extracting text: {e}")
            return None, 0.0
    
    def _score_result(self, detection_conf, ocr_conf, text):
        """
        Calculate quality score for a plate detection result.
        
        Args:
            detection_conf (float): YOLO detection confidence
            ocr_conf (float): OCR confidence
            text (str): Detected text
            
        Returns:
            float: Quality score (0.0 - 1.0)
        """
        # Weighted scoring
        score = 0.0
        
        # Detection confidence (30%)
        score += detection_conf * 0.3
        
        # OCR confidence (40%)
        score += ocr_conf * 0.4
        
        # Text length validity (20%)
        if self.min_text_length <= len(text) <= self.max_text_length:
            score += 0.2
        elif len(text) == self.min_text_length - 1 or len(text) == self.max_text_length + 1:
            score += 0.1  # Close but not perfect
        
        # Alphanumeric ratio (10%)
        # Good plates should be mostly alphanumeric
        if text:
            alnum_ratio = sum(c.isalnum() for c in text) / len(text)
            score += alnum_ratio * 0.1
        
        return score
    
    def _detect_and_read_plate(self, frame, bay_id, frame_idx, metadata=None):
        """
        Detect license plate in frame and extract text.
        
        NEW ADAPTIVE APPROACH: Uses actual car bounding box from detection to focus
        plate search on the detected vehicle, not a fixed ROI. This is more accurate
        and eliminates the need for manual plate_roi configuration.
        
        Args:
            frame (np.ndarray): Input frame
            bay_id (int): Bay identifier
            frame_idx (int): Frame index for logging
            metadata (dict, optional): Frame metadata containing car_bbox
            
        Returns:
            dict: {text, score, detection_conf, ocr_conf, bbox} or None
        """
        try:
            # Get car bbox from metadata (set by ai_worker when car was detected)
            if not metadata or 'car_bbox' not in metadata:
                # No car bbox available - skip this frame
                # This happens when frame was captured but no car was detected in it
                logger.debug(f"Worker {self.worker_id}: Frame {frame_idx} for bay {bay_id} - SKIPPED: No car bbox in metadata")
                return None
            
            car_bbox = metadata['car_bbox']
            x1, y1, x2, y2 = [int(coord) for coord in car_bbox]
     
     # EXPAND car bbox to give plate detector more context
            car_expansion = float(os.getenv('CAR_CROP_EXPANSION', 0.30))
            car_w, car_h = x2 - x1, y2 - y1
            x1_exp = x1 - int(car_w * car_expansion)
            y1_exp = y1 - int(car_h * car_expansion)
            x2_exp = x2 + int(car_w * car_expansion)
            y2_exp = y2 + int(car_h * car_expansion)
     
     # Ensure coordinates are within frame bounds
            h, w = frame.shape[:2]
            x1_exp = max(0, min(x1_exp, w))
            x2_exp = max(0, min(x2_exp, w))
            y1_exp = max(0, min(y1_exp, h))
            y2_exp = min(y2_exp, h)
     
            car_crop = frame[y1_exp:y2_exp, x1_exp:x2_exp]
     
            logger.info(f"Worker {self.worker_id}: Frame {frame_idx} - Car crop: {car_crop.shape}, bbox: [{x1},{y1},{x2},{y2}]")
            
            # Validate car crop
            if car_crop.size == 0:
                logger.warning(f"Worker {self.worker_id}: Frame {frame_idx} - SKIPPED: Empty car crop")
                return None
            
            # Run YOLO plate detection on the car crop
            results = self.model(car_crop, verbose=False)[0]
            
            # Check if any plate detected
            num_detections = len(results.boxes)
            logger.info(f"Worker {self.worker_id}: Frame {frame_idx} - YOLO detected {num_detections} plate(s)")
            
            if num_detections == 0:
                logger.debug(f"Worker {self.worker_id}: Frame {frame_idx} - No plates detected by YOLO")
                return None
            
            # Get highest confidence detection
            best_idx = np.argmax(results.boxes.conf.cpu().numpy())
            detection_conf = float(results.boxes.conf[best_idx])
            bbox = results.boxes.xyxy[best_idx].cpu().numpy()
            
            logger.info(f"Worker {self.worker_id}: Frame {frame_idx} - Best plate detection confidence: {detection_conf:.3f}")
            
            # Extract plate crop from the car crop
            px1, py1, px2, py2 = bbox.astype(int)
            
            # EXPAND CROP BY 30% for better OCR context
            # This provides more pixels and reduces edge artifacts
            plate_h = py2 - py1
            plate_w = px2 - px1
            expansion = self.plate_crop_expansion
            
            # Calculate expanded coordinates
            px1_exp = max(0, int(px1 - plate_w * expansion))
            py1_exp = max(0, int(py1 - plate_h * expansion))
            px2_exp = min(car_crop.shape[1], int(px2 + plate_w * expansion))
            py2_exp = min(car_crop.shape[0], int(py2 + plate_h * expansion))
            
            plate_crop = car_crop[py1_exp:py2_exp, px1_exp:px2_exp]
            
            logger.info(f"Worker {self.worker_id}: Frame {frame_idx} - Plate crop: {plate_crop.shape}, bbox in car: [{px1},{py1},{px2},{py2}]")
            
            if plate_crop.size == 0:
                logger.warning(f"Worker {self.worker_id}: Frame {frame_idx} - SKIPPED: Empty plate crop after expansion")
                return None
            
            # Preprocess plate
            preprocessed = self._preprocess_plate(plate_crop)
            
            # Extract text using OCR
            text, ocr_conf = self._extract_text(preprocessed)
            
            # Check if OCR succeeded
            ocr_failed = (text is None or len(text) < self.min_text_length)
            
            if ocr_failed:
                # OCR failed, but we still want to save the plate crop for debugging
                logger.warning(f"Worker {self.worker_id}: Frame {frame_idx} - "
                            f"Plate detected (conf: {detection_conf:.2f}) but OCR failed (text: {text}, len: {len(text) if text else 0})")
                
                return {
                    'text': None,
                    'score': 0.0,
                    'detection_conf': detection_conf,
                    'ocr_conf': 0.0,
                    'bbox': bbox.tolist(),
                    'frame_idx': frame_idx,
                    'plate_crop': plate_crop,  # Original plate crop for snapshot
                    'plate_preprocessed': preprocessed,  # Preprocessed version for comparison
                    'car_bbox': car_bbox,
                    'ocr_failed': True  # Flag for failed OCR
                }
            
            # Calculate quality score
            score = self._score_result(detection_conf, ocr_conf, text)
            
            logger.info(f"Worker {self.worker_id}: Frame {frame_idx} - "
                        f"Detected '{text}' (score: {score:.3f}, "
                        f"det: {detection_conf:.2f}, ocr: {ocr_conf:.2f})")
            
            return {
                'text': text,
                'score': score,
                'detection_conf': detection_conf,
                'ocr_conf': ocr_conf,
                'bbox': bbox.tolist(),
                'frame_idx': frame_idx,
                'plate_crop': plate_crop,  # For snapshot
                'car_bbox': car_bbox,
                'ocr_failed': False
            }
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error detecting plate in frame {frame_idx}: {e}")
            return None
    
    def _save_plate_snapshot(self, session_id, plate_crop, plate_text, frame_idx=None, failed=False):
        """
        Save plate snapshot to disk.
        
        Args:
            session_id (int): Session ID
            plate_crop (np.ndarray): Plate crop image
            plate_text (str): Detected plate text (or "FAILED_OCR" if OCR failed)
            frame_idx (int, optional): Frame index for failed OCR snapshots
            failed (bool): Whether this is a failed OCR attempt
            
        Returns:
            str: Snapshot file path or None
        """
        try:
            if not self.save_snapshots:
                return None
            
            # Create directory if needed
            os.makedirs(self.snapshot_dir, exist_ok=True)
            
            # Generate filename
            if failed:
                # For failed OCR: Include frame index and timestamp for uniqueness
                timestamp = int(time.time() * 1000)  # Milliseconds
                filename = f"session_{session_id}_FAILED_OCR_frame{frame_idx}_{timestamp}.jpg"
            else:
                # For successful OCR: Use plate text
                filename = f"session_{session_id}_{plate_text}.jpg"
            
            filepath = os.path.join(self.snapshot_dir, filename)
            
            # Save image
            cv2.imwrite(filepath, plate_crop)
            
            logger.info(f"Worker {self.worker_id}: Saved plate snapshot: {filepath}")
            return filepath
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error saving plate snapshot: {e}")
            return None
    
    def _select_best_plate_with_consensus(self, candidates):
        """
        Select best plate using both score AND consensus voting.
        If multiple frames agree on same text, boost confidence.
        
        Args:
            candidates (list): List of candidate detections
            
        Returns:
            dict: Best plate detection or None
        """
        try:
            if not candidates:
                return None
            
            # If consensus voting disabled, just return highest score
            if not self.enable_consensus:
                return max(candidates, key=lambda x: x['score'])
            
            # Count occurrences of each plate text
            from collections import Counter
            text_counts = Counter(c['text'] for c in candidates)
            
            # If we have consensus (same text in N+ frames), prioritize it
            most_common_text, count = text_counts.most_common(1)[0]
            
            if count >= self.consensus_min_frames:
                # Find best scoring instance of the consensus text
                consensus_candidates = [c for c in candidates if c['text'] == most_common_text]
                best = max(consensus_candidates, key=lambda x: x['score'])
                
                # Boost score for consensus
                original_score = best['score']
                best['score'] *= self.consensus_boost
                best['consensus_count'] = count
                
                logger.info(f"Worker {self.worker_id}: Consensus boost applied! '{most_common_text}' "
                          f"appeared in {count} frames (score: {original_score:.3f} → {best['score']:.3f})")
                return best
            
            # No strong consensus - return highest score
            best = max(candidates, key=lambda x: x['score'])
            logger.debug(f"Worker {self.worker_id}: No consensus (max count: {count}), using highest score")
            return best
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Consensus voting error: {e}")
            # Fallback to highest score
            return max(candidates, key=lambda x: x['score']) if candidates else None
    
    def _process_detection_request(self, bay_id, session_id, entry_timestamp, patience_start_time):

        """
        Process a single plate detection request.
        
        Args:
            bay_id (int): Bay identifier
            session_id (int): Database session ID
            entry_timestamp (float): Entry confirmation timestamp
            patience_start_time (float): When car was first detected
        """
        try:
            logger.info(f"Worker {self.worker_id}: Processing plate detection for "
                       f"bay {bay_id}, session {session_id}")
            
            self.plates_processed += 1
            
            logger.info(f"Worker {self.worker_id}: Collecting frames from patience_start={patience_start_time:.2f} to entry={entry_timestamp:.2f}")
            
            # Collect frames from time window
            frames = self._collect_frames(bay_id, patience_start_time, entry_timestamp)
            
            if not frames:
                logger.warning(f"Worker {self.worker_id}: No frames collected for bay {bay_id}, session {session_id}")
                return
            
            logger.info(f"Worker {self.worker_id}: Collected {len(frames)} frames for analysis")
            
            # ENHANCEMENT: Select only the sharpest frames for analysis
            # This significantly improves accuracy and reduces processing time
            original_frame_count = len(frames)
            frames = self._select_sharp_frames(frames)
            
            if original_frame_count != len(frames):
                logger.info(f"Worker {self.worker_id}: Frame quality filter: "
                          f"{original_frame_count} → {len(frames)} frames")
            
            # Analyze selected frames
            candidates = []  # Successful OCR results
            failed_ocr_plates = []  # Plates detected but OCR failed
            
            for idx, (frame, timestamp, metadata) in enumerate(frames):
                
                # Pass metadata (contains car_bbox) to plate detection
                result = self._detect_and_read_plate(frame, bay_id, idx, metadata)
                if result:
                    if result.get('ocr_failed', False):
                        # Plate detected but OCR failed - save for debugging
                        failed_ocr_plates.append(result)
                    else:
                        # Successful OCR
                        candidates.append(result)
            
            # Save ALL failed OCR attempts for debugging
            if failed_ocr_plates:
                logger.info(f"Worker {self.worker_id}: Saving {len(failed_ocr_plates)} failed OCR plates for debugging")
                for failed_plate in failed_ocr_plates:
                    # Save original plate crop
                    self._save_plate_snapshot(
                        session_id,
                        failed_plate['plate_crop'],
                        "FAILED_OCR_original",
                        frame_idx=failed_plate['frame_idx'],
                        failed=True
                    )
                    # Save preprocessed version for comparison
                    if 'plate_preprocessed' in failed_plate:
                        self._save_plate_snapshot(
                            session_id,
                            failed_plate['plate_preprocessed'],
                            "FAILED_OCR_preprocessed",
                            frame_idx=failed_plate['frame_idx'],
                            failed=True
                        )
            
            if not candidates:
                logger.warning(f"Worker {self.worker_id}: No plates detected in {len(frames)} frames "
                             f"for bay {bay_id}, session {session_id}")
                if failed_ocr_plates:
                    logger.warning(f"Worker {self.worker_id}: However, {len(failed_ocr_plates)} plates were detected "
                                 f"but OCR failed - check saved snapshots for debugging")
                return
            
            # ENHANCEMENT: Select best candidate using consensus voting
            # This boosts confidence when multiple frames agree
            best_plate = self._select_best_plate_with_consensus(candidates)
            
            if not best_plate:
                logger.error(f"Worker {self.worker_id}: Consensus voting failed for session {session_id}")
                return
            
            consensus_info = f" (consensus: {best_plate.get('consensus_count', 1)} frames)" if 'consensus_count' in best_plate else ""
            logger.info(f"Worker {self.worker_id}: Best plate for session {session_id}: "
                       f"'{best_plate['text']}' (score: {best_plate['score']:.3f}, "
                       f"from {len(candidates)} candidates){consensus_info}")
            
            self.plates_detected += 1
            self.ocr_successes += 1
            
            # Save snapshot
            snapshot_path = self._save_plate_snapshot(
                session_id,
                best_plate['plate_crop'],
                best_plate['text']
            )
            
            # Update database
            success = self.db_manager.update_session_plate_number(
                session_id=session_id,
                plate_number=best_plate['text'],
                plate_snap_path=snapshot_path
            )
            
            if success:
                logger.info(f"Worker {self.worker_id}: Updated database for session {session_id} "
                           f"with plate '{best_plate['text']}'")
            else:
                logger.error(f"Worker {self.worker_id}: Failed to update database for session {session_id}")
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error processing detection request: {e}")


    def _collect_exit_frames(self, bay_id, exit_start_timestamp):
        """
        Collect frames for exit plate detection using LOOKBACK strategy.
        
        STRATEGY:
        - Exit started at exit_start_timestamp (after 5 no-detections)
        - Look back N frames in Redis history (car was still visible)
        - Analyze last 15-20 frames when car was still present
        
        Args:
            bay_id (int): Bay identifier
            exit_start_timestamp (float): When exit patience started
            
        Returns:
            list: List of (frame, timestamp, metadata) tuples
        """
        try:
            lookback_frames = int(os.getenv('PLATE_EXIT_LOOKBACK_FRAMES', 50))
            analysis_frames = int(os.getenv('PLATE_EXIT_ANALYSIS_FRAMES', 20))
            
            logger.info(f"Worker {self.worker_id}: Collecting exit frames for bay {bay_id}")
            logger.info(f"  Lookback: {lookback_frames} frames, Analyze: {analysis_frames} frames")
            
            # Get history frames from Redis
            history_frames = self.redis_client.get_history_frames(bay_id, count=lookback_frames)
            
            if not history_frames:
                logger.warning(f"Worker {self.worker_id}: No history frames available for bay {bay_id}")
                return []
            
            # Filter frames that are BEFORE exit started
            # These are frames when car was still visible
            frames_before_exit = [
                (frame, ts, metadata) 
                for frame, ts, metadata in history_frames 
                if ts < exit_start_timestamp
            ]
            
            if not frames_before_exit:
                logger.warning(f"Worker {self.worker_id}: No frames before exit for bay {bay_id}")
                return []
            
            # Take the LAST N frames (most recent before exit)
            # These are the best frames - car still present but about to leave
            selected_frames = frames_before_exit[-analysis_frames:]
            
            logger.info(f"Worker {self.worker_id}: Selected {len(selected_frames)} frames "
                       f"from {len(frames_before_exit)} available before exit")
            
            return selected_frames
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error collecting exit frames: {e}")
            return []

    def _process_exit_plate_detection(self, bay_id, session_id, exit_start_timestamp):
        """
        Process exit plate detection for verification or fallback.
        
        LOGIC:
        - If entry plate exists: Verify it matches
        - If entry plate missing: Fill it with exit detection
        - NO database schema changes: Use existing plate_number column
        
        Args:
            bay_id (int): Bay identifier
            session_id (int): Database session ID
            exit_start_timestamp (float): When exit patience started
        """
        try:
            logger.info(f"Worker {self.worker_id}: Processing EXIT plate detection for "
                       f"bay {bay_id}, session {session_id}")
            
            self.plates_processed += 1
            
            # Check if entry plate exists
            entry_plate = self.db_manager.get_session_plate_number(session_id)
            
            # Collect frames using lookback strategy
            frames = self._collect_exit_frames(bay_id, exit_start_timestamp)
            
            if not frames:
                logger.warning(f"Worker {self.worker_id}: No exit frames collected for bay {bay_id}")
                return
            
            # DISABLED: Frame quality filtering for exit (same reason as entry)
            # Coverage > sharpness for narrow time windows
            # original_frame_count = len(frames)
            # frames = self._select_sharp_frames(frames)
            # 
            # if original_frame_count != len(frames):
            #     logger.info(f"Worker {self.worker_id}: Exit frame quality filter: "
            #               f"{original_frame_count} → {len(frames)} frames")
            
            logger.info(f"Worker {self.worker_id}: Analyzing ALL {len(frames)} exit frames (no quality filtering)")
            
            # Analyze frames for plate detection
            candidates = []
            failed_ocr_plates = []
            
            for idx, (frame, timestamp, metadata) in enumerate(frames):
                result = self._detect_and_read_plate(frame, bay_id, idx, metadata)
                if result:
                    if result.get('ocr_failed', False):
                        failed_ocr_plates.append(result)
                    else:
                        candidates.append(result)
            
            # Save failed OCR attempts for debugging
            if failed_ocr_plates:
                logger.info(f"Worker {self.worker_id}: Saving {len(failed_ocr_plates)} failed EXIT OCR plates")
                for failed_plate in failed_ocr_plates:
                    # Save original
                    self._save_plate_snapshot(
                        session_id, failed_plate['plate_crop'],
                        "EXIT_FAILED_OCR_original", frame_idx=failed_plate['frame_idx'], failed=True
                    )
                    # Save preprocessed
                    if 'plate_preprocessed' in failed_plate:
                        self._save_plate_snapshot(
                            session_id, failed_plate['plate_preprocessed'],
                            "EXIT_FAILED_OCR_preprocessed", frame_idx=failed_plate['frame_idx'], failed=True
                        )
            
            if not candidates:
                logger.warning(f"Worker {self.worker_id}: No exit plates detected for session {session_id}")
                if failed_ocr_plates:
                    logger.warning(f"Worker {self.worker_id}: However, {len(failed_ocr_plates)} plates detected "
                                 f"but OCR failed - check snapshots")
                return
            
            # ENHANCEMENT: Select best exit plate using consensus voting
            best_exit_plate = self._select_best_plate_with_consensus(candidates)
            
            if not best_exit_plate:
                return
                
            consensus_info = f" (consensus: {best_exit_plate.get('consensus_count', 1)} frames)" if 'consensus_count' in best_exit_plate else ""
            logger.info(f"Worker {self.worker_id}: Best EXIT plate: '{best_exit_plate['text']}' "
                       f"(score: {best_exit_plate['score']:.3f}){consensus_info}")
            
            # VERIFICATION/FALLBACK LOGIC
            if entry_plate:
                # Entry plate exists - VERIFY
                if best_exit_plate['text'] == entry_plate:
                    logger.info(f"Worker {self.worker_id}: ✅ EXIT PLATE VERIFIED: '{best_exit_plate['text']}' "
                               f"matches entry for session {session_id}")
                    # No database update needed - already correct
                else:
                    logger.warning(f"Worker {self.worker_id}: ⚠️ PLATE MISMATCH: "
                                  f"Entry='{entry_plate}' vs Exit='{best_exit_plate['text']}' "
                                  f"for session {session_id}")
                    # Keep entry plate (more reliable - car was entering, not leaving)
                    # Just log the mismatch for investigation
            else:
                # No entry plate - FILL IT
                logger.info(f"Worker {self.worker_id}: 📝 FILLING MISSING PLATE: '{best_exit_plate['text']}' "
                           f"for session {session_id} (entry detection failed)")
                
                # Save snapshot
                snapshot_path = self._save_plate_snapshot(
                    session_id,
                    best_exit_plate['plate_crop'],
                    best_exit_plate['text']
                )
                
                # Update database with exit-detected plate
                success = self.db_manager.update_session_plate_number(
                    session_id=session_id,
                    plate_number=best_exit_plate['text'],
                    plate_snap_path=snapshot_path
                )
                
                if success:
                    self.plates_detected += 1
                    self.ocr_successes += 1
                    logger.info(f"Worker {self.worker_id}: Updated database with exit-detected plate")
                else:
                    logger.error(f"Worker {self.worker_id}: Failed to update database")
            
        except Exception as e:
            logger.error(f"Worker {self.worker_id}: Error processing exit plate detection: {e}")
    
    def _process_loop(self):
        """
        Main processing loop.
        Consumes plate detection triggers from Redis queue using consumer groups.
        This ensures each trigger is processed by exactly ONE worker.
        """
        queue_key = 'plate:detection:queue'
        group_name = 'plate_workers'
        consumer_name = f'worker_{self.worker_id}'
        
        logger.info(f"Worker {self.worker_id}: Starting plate detection loop")
        
        # Create consumer group if it doesn't exist
        try:
            self.redis_client.client.xgroup_create(
                queue_key,
                group_name,
                id='0',
                mkstream=True
            )
            logger.info(f"Worker {self.worker_id}: Created consumer group '{group_name}'")
        except Exception as e:
            # Group already exists, that's fine
            logger.debug(f"Worker {self.worker_id}: Consumer group already exists: {e}")
        
        while self.running:
            try:
                # Consume from queue using consumer group
                # This ensures ONLY ONE worker processes each message
                messages = self.redis_client.client.xreadgroup(
                    groupname=group_name,
                    consumername=consumer_name,
                    streams={queue_key: '>'},  # '>' means only new messages
                    count=1,
                    block=1000  # Block for 1 second
                )
                
                if not messages:
                    continue
                
                # Process each trigger
                for stream, message_list in messages:
                    for message_id, data in message_list:
                        try:
                            bay_id = int(data[b'bay_id'].decode())
                            session_id = int(data[b'session_id'].decode())
                            # Check detection type
                            detection_type = data.get(b'detection_type', b'entry').decode()
                            
                            if detection_type == 'exit':
                                # Exit plate detection (verification/fallback)
                                exit_start_timestamp = float(data[b'exit_start_timestamp'].decode())
                                self._process_exit_plate_detection(bay_id, session_id, exit_start_timestamp)
                            else:
                                # Entry plate detection (existing logic)
                                entry_timestamp = float(data[b'entry_timestamp'].decode())
                                
                                # Extract patience start time
                                if b'patience_start_time' in data:
                                    patience_start_time = float(data[b'patience_start_time'].decode())
                                else:
                                    patience_start_time = entry_timestamp - 3.0
                                
                                self._process_detection_request(bay_id, session_id, entry_timestamp, patience_start_time)
                            
                            # Acknowledge message (mark as processed)
                            self.redis_client.client.xack(queue_key, group_name, message_id)
                            
                        except Exception as e:
                            logger.error(f"Worker {self.worker_id}: Error processing message: {e}")
                
            except Exception as e:
                logger.error(f"Worker {self.worker_id}: Error in process loop: {e}")
                time.sleep(1)
        
        logger.info(f"Worker {self.worker_id}: Plate detection loop ended")
    
    def get_stats(self):
        """
        Get worker statistics.
        
        Returns:
            dict: Statistics dictionary
        """
        return {
            'worker_id': self.worker_id,
            'running': self.running,
            'plates_processed': self.plates_processed,
            'plates_detected': self.plates_detected,
            'ocr_successes': self.ocr_successes
        }


class LicensePlateWorkerPool:
    """
    Manages a pool of license plate workers for parallel processing.
    """
    
    def __init__(self, bay_configs, redis_client, db_manager, num_workers=None):
        """
        Initialize plate worker pool.
        
        Args:
            bay_configs (list): List of bay configurations
            redis_client (RedisClient): Redis client instance
            db_manager (DatabaseManager): Database manager instance
            num_workers (int, optional): Number of workers (default from env)
        """
        self.bay_configs = bay_configs
        self.redis_client = redis_client
        self.db_manager = db_manager
        self.num_workers = num_workers or int(os.getenv('NUM_PLATE_WORKERS', 2))
        self.workers = []
        
        logger.info(f"LicensePlateWorkerPool initialized with {self.num_workers} workers")
    
    def start_all(self):
        """Start all plate workers."""
        for i in range(self.num_workers):
            worker = LicensePlateWorker(
                worker_id=i,
                bay_configs=self.bay_configs,
                redis_client=self.redis_client,
                db_manager=self.db_manager
            )
            worker.start()
            self.workers.append(worker)
        
        logger.info(f"Started {len(self.workers)} plate workers")
    
    def stop_all(self):
        """Stop all plate workers."""
        for worker in self.workers:
            worker.stop()
        
        logger.info("All plate workers stopped")
    
    def get_all_stats(self):
        """
        Get statistics for all workers.
        
        Returns:
            list: List of worker stats dictionaries
        """
        return [worker.get_stats() for worker in self.workers]
