import cv2
import os
import sys
import logging
import numpy as np
from dotenv import load_dotenv
from ultralytics import YOLO

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger("OCR_TEST")

# Add project root to path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

try:
    from services.plate_worker import LicensePlateWorker
except ImportError as e:
    logger.error(f"Failed to import LicensePlateWorker: {e}")
    sys.exit(1)

# Mock dependencies since we only need the detection logic, not DB/Redis
class DummyRedis: 
    def get_history_frames(self, *args, **kwargs): return []
    def consume_frames(self, *args, **kwargs): return []

class DummyDB: 
    def update_session_plate_number(self, *args, **kwargs): return True
    def get_session_plate_number(self, *args, **kwargs): return None

def test_ocr_on_image(image_path):
    """
    Run the full OCR pipeline on a single image.
    """
    if not os.path.exists(image_path):
        logger.error(f"Image file not found: {image_path}")
        return

    logger.info("="*60)
    logger.info(f"TESTING OCR ON: {os.path.basename(image_path)}")
    logger.info("="*60)

    # 1. Initialize Worker with Dummy Dependencies
    # We pass empty configs because we'll manually feed the image
    logger.info("Initializing LicensePlateWorker...")
    worker = LicensePlateWorker(
        worker_id=99, 
        bay_configs=[{'bay_id': 6, 'plate_roi': None}], 
        redis_client=DummyRedis(), 
        db_manager=DummyDB()
    )

    # 2. Load Models
    logger.info("Loading models (this may take a moment)...")
    if not worker._load_models():
        logger.error("Failed to load plate detection models!")
        return

    # Load Car Detection Model (to find the car first)
    car_model_path = os.getenv('CAR_MODEL_PATH', 'models/yolov8s.pt')
    logger.info(f"Loading car model from {car_model_path}...")
    try:
        car_model = YOLO(car_model_path)
    except Exception as e:
        logger.error(f"Failed to load car model: {e}")
        return

    # 3. Read Image
    frame = cv2.imread(image_path)
    if frame is None:
        logger.error("Failed to read image file (cv2 returned None)")
        return
    
    h, w = frame.shape[:2]
    logger.info(f"Image loaded: {w}x{h}")

    # 4. Detect Cars
    logger.info("Detecting cars...")
    # Class 2 is car, 7 is truck in COCO dataset
    results = car_model(frame, classes=[2, 7], verbose=False)[0]
    
    if len(results.boxes) == 0:
        logger.warning("No cars detected in the image!")
        return

    logger.info(f"Found {len(results.boxes)} vehicle(s)")

    # Create output directory for debug images
    output_dir = "test_output"
    os.makedirs(output_dir, exist_ok=True)
    logger.info(f"Debug images will be saved to: {os.path.abspath(output_dir)}")

    # 5. Process Each Car
    for i, box in enumerate(results.boxes):
        x1, y1, x2, y2 = box.xyxy[0].cpu().numpy()
        conf = float(box.conf[0])
        
        # Calculate center to filter for "bottom" car (Bay 6)
        cy = (y1 + y2) / 2
        
        # Heuristic: Only process cars in the lower 60% of the image (likely Bay 6)
        # unless it's the only car
        is_target_car = (cy > h * 0.4)
        
        status = "TARGET" if is_target_car else "BACKGROUND"
        logger.info(f"Car {i}: Conf={conf:.2f}, Box=[{x1:.0f}, {y1:.0f}, {x2:.0f}, {y2:.0f}] - {status}")
        
        if not is_target_car:
            continue

        # Prepare metadata for the worker
        metadata = {'car_bbox': [x1, y1, x2, y2]}
        
        # RUN THE PIPELINE
        logger.info(f"Running Plate Detection Pipeline on Car {i}...")
        result = worker._detect_and_read_plate(frame, 6, 0, metadata)
        
        if result:
            # Save the crops for inspection
            plate_crop = result.get('plate_crop')
            
            if plate_crop is not None:
                # Save original crop
                orig_path = os.path.join(output_dir, f"car_{i}_1_original.jpg")
                cv2.imwrite(orig_path, plate_crop)
                
                # Run preprocessing explicitly to save the debug image
                # (The worker does this internally, but we want to see the result)
                preprocessed = worker._preprocess_plate(plate_crop)
                prep_path = os.path.join(output_dir, f"car_{i}_2_preprocessed.jpg")
                cv2.imwrite(prep_path, preprocessed)
                
                logger.info(f"  Saved debug crops: {orig_path}, {prep_path}")
            
            if result.get('ocr_failed', False):
                logger.warning(f"  ❌ Plate detected but OCR FAILED (Confidence too low)")
                logger.info(f"  Detection Conf: {result.get('detection_conf', 0):.2f}")
            else:
                text = result.get('text', 'UNKNOWN')
                score = result.get('score', 0.0)
                ocr_conf = result.get('ocr_conf', 0.0)
                logger.info(f"  ✅ SUCCESS! Detected Text: '{text}'")
                logger.info(f"  Score: {score:.3f} (OCR Conf: {ocr_conf:.2f})")
        else:
            logger.warning(f"  ❌ No plate detected on this car.")

if __name__ == "__main__":
    load_dotenv()
    
    # Default image from user request
    default_img = r"C:\Users\Muhammad Saad Akhtar\Desktop\Bay Detection Car\Toyota Gujranwala NVR 1_Bay12_sub_20251126175640_@2.jpg"
    
    # Allow command line argument for different images
    if len(sys.argv) > 1:
        img_path = sys.argv[1]
    else:
        img_path = default_img
        
    test_ocr_on_image(img_path)
