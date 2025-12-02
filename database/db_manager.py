"""
Database Manager for Bay Occupancy Detection System

Handles all database operations including:
- Fetching enabled bays
- Creating occupancy sessions
- Updating session exit times
- Future: Updating license plate information

Uses connection pooling for optimal performance.
"""

import psycopg2
from psycopg2 import pool, extras
from datetime import datetime, timezone
import os
from dotenv import load_dotenv
import logging

# Load environment variables
load_dotenv()

logger = logging.getLogger(__name__)


class DatabaseManager:
    """Manages PostgreSQL database connections and operations with connection pooling."""
    
    def __init__(self):
        """Initialize database connection pool."""
        try:
            self.connection_pool = psycopg2.pool.ThreadedConnectionPool(
                minconn=int(os.getenv('DB_POOL_MIN_CONN', 2)),
                maxconn=int(os.getenv('DB_POOL_MAX_CONN', 10)),
                host=os.getenv('DB_HOST', 'localhost'),
                port=int(os.getenv('DB_PORT', 5432)),
                database=os.getenv('DB_NAME'),
                user=os.getenv('DB_USER'),
                password=os.getenv('DB_PASSWORD')
            )
            logger.info("Database connection pool initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize database connection pool: {e}")
            raise
    
    def get_connection(self):
        """Get a connection from the pool."""
        return self.connection_pool.getconn()
    
    def return_connection(self, conn):
        """Return a connection to the pool."""
        self.connection_pool.putconn(conn)
    
    def close_all_connections(self):
        """Close all connections in the pool."""
        if self.connection_pool:
            self.connection_pool.closeall()
            logger.info("All database connections closed")
    
    def get_enabled_bays(self):
        """
        Fetch all enabled bays from the database.
        
        Returns:
            list: List of dictionaries containing bay information
                  [{bay_id, bay_name, camera_rtsp_url}, ...]
        """
        conn = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor(cursor_factory=extras.RealDictCursor)
            
            query = """
                SELECT bay_id, bay_name, camera_rtsp_url
                FROM bays
                WHERE camera_enabled = TRUE
                ORDER BY bay_id
            """
            
            cursor.execute(query)
            bays = cursor.fetchall()
            cursor.close()
            
            logger.info(f"Fetched {len(bays)} enabled bays from database")
            return [dict(bay) for bay in bays]
            
        except Exception as e:
            logger.error(f"Error fetching enabled bays: {e}")
            return []
        finally:
            if conn:
                self.return_connection(conn)
    
    def insert_occupancy_entry(self, bay_id, entry_snap_path=None):
        """
        Create a new occupancy session when a car enters a bay.
        
        Args:
            bay_id (int): Bay identifier
            entry_snap_path (str, optional): Path to entry snapshot image
        
        Returns:
            int: session_id of the newly created session, or None on failure
        """
        conn = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            
            query = """
                INSERT INTO occupancy_sessions 
                (bay_id, enter_time, entry_snap_path, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING session_id
            """
            
            now = datetime.now(timezone.utc)
            cursor.execute(query, (bay_id, now, entry_snap_path, now, now))
            session_id = cursor.fetchone()[0]
            
            conn.commit()
            cursor.close()
            
            logger.info(f"Created occupancy session {session_id} for bay {bay_id}")
            return session_id
            
        except Exception as e:
            if conn:
                conn.rollback()
            logger.error(f"Error inserting occupancy entry for bay {bay_id}: {e}")
            return None
        finally:
            if conn:
                self.return_connection(conn)
    
    def update_occupancy_exit(self, session_id, exit_snap_path=None):
        """
        Update an occupancy session when a car exits a bay.
        Calculates duration and sets exit time.
        
        Args:
            session_id (int): Session identifier
            exit_snap_path (str, optional): Path to exit snapshot image
        
        Returns:
            bool: True if update successful, False otherwise
        """
        conn = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            
            # Calculate duration in minutes
            query = """
                UPDATE occupancy_sessions
                SET 
                    exit_time = %s,
                    duration_minutes = EXTRACT(EPOCH FROM (%s - enter_time)) / 60.0,
                    exit_snap_path = %s,
                    updated_at = %s
                WHERE session_id = %s
            """
            
            now = datetime.now(timezone.utc)
            cursor.execute(query, (now, now, exit_snap_path, now, session_id))
            
            conn.commit()
            cursor.close()
            
            logger.info(f"Updated occupancy session {session_id} with exit time")
            return True
            
        except Exception as e:
            if conn:
                conn.rollback()
            logger.error(f"Error updating occupancy exit for session {session_id}: {e}")
            return False
        finally:
            if conn:
                self.return_connection(conn)
    
    def update_session_plate_number(self, session_id, plate_number, plate_snap_path=None):
        """
        Update an occupancy session with detected license plate information.
        
        Args:
            session_id (int): Session identifier
            plate_number (str): Detected license plate number
            plate_snap_path (str, optional): Path to plate snapshot image
        
        Returns:
            bool: True if update successful, False otherwise
        """
        conn = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            
            query = """
                UPDATE occupancy_sessions
                SET 
                    license_plate = %s,
                    plate_snap_path = %s,
                    updated_at = %s
                WHERE session_id = %s
            """
            
            now = datetime.now(timezone.utc)
            cursor.execute(query, (plate_number, plate_snap_path, now, session_id))
            
            conn.commit()
            cursor.close()
            
            logger.info(f"Updated session {session_id} with license plate: {plate_number}")
            return True
            
        except Exception as e:
            if conn:
                conn.rollback()
            logger.error(f"Error updating license plate for session {session_id}: {e}")
            return False
        finally:
            if conn:
                self.return_connection(conn)
    
    def get_active_session(self, bay_id):
        """
        Get the active (no exit_time) occupancy session for a bay.
        
        Args:
            bay_id (int): Bay identifier
        
        Returns:
            dict: Session information or None if no active session
        """
        conn = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor(cursor_factory=extras.RealDictCursor)
            
            query = """
                SELECT session_id, bay_id, enter_time, license_plate
                FROM occupancy_sessions
                WHERE bay_id = %s AND exit_time IS NULL
                ORDER BY enter_time DESC
                LIMIT 1
            """
            
            cursor.execute(query, (bay_id,))
            session = cursor.fetchone()
            cursor.close()
            
            return dict(session) if session else None
            
        except Exception as e:
            logger.error(f"Error fetching active session for bay {bay_id}: {e}")
            return None
        finally:
            if conn:
                self.return_connection(conn)

    def get_session_plate_number(self, session_id):
        """
        Get plate number for a session (if exists).
        
        Args:
            session_id (int): Session ID
            
        Returns:
            str or None: Plate number if exists, None otherwise
        """
        conn = None
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            
            query = "SELECT license_plate FROM occupancy_sessions WHERE session_id = %s"
            
            cursor.execute(query, (session_id,))
            result = cursor.fetchone()
            
            cursor.close()
            return result[0] if result and result[0] else None
            
        except Exception as e:
            logger.error(f"Error getting plate number for session {session_id}: {e}")
            return None
        finally:
            if conn:
                self.return_connection(conn)
