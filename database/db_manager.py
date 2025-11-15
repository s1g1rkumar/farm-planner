import mysql.connector
import contextlib
import numpy as np
import math
import datetime
from typing import Dict, Tuple, List, Any, Optional

# --- For Password Hashing (MUST BE INSTALLED: pip install bcrypt) ---
import bcrypt 
# --------------------------------------------------------------------

# --- MySQL Configuration ---
DB_CONFIG = {
    'user': 'root',
    'password': 'Sagar@6664',
    'host': 'localhost',
    'database': 'farm_data_db'
}

class DatabaseManager:
    """Manages connections and transactions for the MySQL farm_data_db."""
    def __init__(self):
        self.config = DB_CONFIG

    @contextlib.contextmanager
    def get_connection(self):
        """A context manager that opens a MySQL connection and ensures it's closed."""
        conn = None
        try:
            conn = mysql.connector.connect(**self.config)
            yield conn
        except mysql.connector.Error as err:
            print(f"Database Connection Error: {err}")
            # Raise a custom error that the caller can catch to skip DB operations
            raise RuntimeError("Database connection failed.") from err
        finally:
            if conn and conn.is_connected():
                conn.close()

    def register_user(self, username: str, password_hash: bytes) -> bool:
        """
        Saves a new user with a hashed password to the 'users' table.
        Returns True on success, False if the username already exists or on other errors.
        """
        cursor: Optional[Any] = None
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                # Check if user already exists
                cursor.execute("SELECT id FROM users WHERE username = %s", (username,))
                if cursor.fetchone():
                    return False # User already exists

                # Insert new user
                cursor.execute("""
                    INSERT INTO users (username, password_hash)
                    VALUES (%s, %s)
                """, (username, password_hash))
                conn.commit()
                return True
        except RuntimeError:
            print("Skipping database save due to connection error.")
            return False
        except mysql.connector.Error as e:
            if 'conn' in locals() and conn is not None:
                conn.rollback()
            print(f"Database registration error: {e}")
            return False
        except Exception as e:
            print(f"General database error during registration: {e}")
            return False
        finally:
            if cursor:
                cursor.close()

    def get_user_credentials(self, username: str) -> Optional[Dict[str, Any]]:
        """
        Fetches the user's ID and hashed password from the 'users' table.
        Returns a dictionary or None if the user is not found.
        """
        cursor: Optional[Any] = None
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor(dictionary=True)
                cursor.execute("""
                    SELECT id, password_hash FROM users WHERE username = %s
                """, (username,))
                return cursor.fetchone()
        except RuntimeError:
            print("Skipping database fetch due to connection error.")
            return None
        except Exception as e:
            print(f"Database read error during get_user_credentials: {e}")
            return None
        finally:
            if cursor:
                cursor.close()

    # =================================================================
    # The rest of the original methods (save_weather_history, 
    # save_weather_forecast, get_weather_records, get_weather_forecast) 
    # go here, unchanged.
    # =================================================================

    def save_weather_history(self, history_data: Dict[str, Tuple[List[datetime.date], np.ndarray]], lat: float, lon: float) -> List[str]:
        # ... (Original implementation)
        saved_params = []
        # Initialize cursor outside the try block for scope access in finally
        cursor: Optional[Any] = None 
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                
                for param, data_tuple in history_data.items():
                    dates, values = data_tuple
                    
                    if isinstance(values, np.ndarray):
                        values = values.tolist()

                    records = []
                    for date, value in zip(dates, values):
                        # Filter out missing or invalid data points
                        if value is None or (isinstance(value, (int, float)) and (math.isnan(value) or value < -998)):
                            continue
                        records.append((lat, lon, date, param, value))

                    if not records:
                        continue

                    cursor.executemany("""
                        INSERT INTO weather_history (latitude, longitude, date, parameter, value)
                        VALUES (%s, %s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE 
                        value=VALUES(value)
                    """, records)
                    conn.commit()
                    saved_params.append(param)
        except RuntimeError:
            print("Skipping database save due to connection error.")
        except Exception as e:
            # Check if conn was locally defined and is not None before rollback
            if 'conn' in locals() and conn is not None:
                conn.rollback()
            print(f"Database write error during save_weather_history: {e}")
        finally:
            # Cleanly close cursor if it was successfully initialized
            if cursor: 
                cursor.close()
            return saved_params

    def save_weather_forecast(self, forecast_data: Dict[str, Tuple[List[datetime.date], np.ndarray]], lat: float, lon: float) -> List[str]:
        # ... (Original implementation)
        saved_params = []
        # Initialize cursor outside the try block for scope access in finally
        cursor: Optional[Any] = None
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                
                # Use current datetime for timestamp_generated (when the forecast was run)
                timestamp_generated = datetime.datetime.now()
                
                for param, data_tuple in forecast_data.items():
                    dates, values = data_tuple
                    
                    if isinstance(values, np.ndarray):
                        values = values.tolist()

                    records = []
                    for date, mean_value in zip(dates, values):
                        # Use the single API value as the mean_value
                        if mean_value is None or (isinstance(mean_value, (int, float)) and (math.isnan(mean_value) or mean_value < -998)):
                            continue
                        
                        # Data order for the table:
                        # (timestamp_generated, lat, lon, parameter_name, forecast_date, mean_value, probability_above_threshold)
                        records.append((
                            timestamp_generated, 
                            lat, 
                            lon, 
                            param, # Stored as parameter_name in DB
                            date,  # Stored as forecast_date in DB
                            mean_value, # Stored as mean_value in DB
                            None # Set probability_above_threshold to NULL as POWER API doesn't provide it
                        ))

                    if not records:
                        continue

                    # Target: weather_forecasts table (with 's')
                    cursor.executemany("""
                        INSERT INTO weather_forecasts 
                        (timestamp_generated, latitude, longitude, parameter_name, forecast_date, mean_value, probability_above_threshold)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """, records)
                    conn.commit()
                    saved_params.append(param)
        except RuntimeError:
            print("Skipping database save due to connection error.")
        except Exception as e:
            if 'conn' in locals() and conn is not None:
                conn.rollback()
            print(f"Database write error during save_weather_forecast: {e}")
        finally:
            if cursor:
                cursor.close()
            return saved_params
   
    def get_weather_records(self, lat: float, lon: float, parameter: str) -> List[Dict[str, Any]]:
        # ... (Original implementation)
        rows = []
        # Initialize cursor outside the try block for scope access in finally
        cursor: Optional[Any] = None
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor(dictionary=True)
                cursor.execute("""
                    SELECT date, value FROM weather_history
                    WHERE latitude=%s AND longitude=%s AND parameter=%s
                    ORDER BY date ASC
                """, (lat, lon, parameter))
                rows = cursor.fetchall()
        except RuntimeError:
            print("Skipping database fetch due to connection error.")
        except Exception as e:
            print(f"Database read error: {e}")
        finally:
            if cursor:
                cursor.close()
            return rows

    def get_weather_forecast(self, lat: float, lon: float, parameter: str) -> List[Dict[str, Any]]:
        # ... (Original implementation)
        rows = []
        # Initialize cursor outside the try block for scope access in finally
        cursor: Optional[Any] = None
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor(dictionary=True)
                
                # 1. Find the latest timestamp a forecast was generated for this location/parameter
                cursor.execute("""
                    SELECT MAX(timestamp_generated) AS latest_timestamp
                    FROM weather_forecasts
                    WHERE latitude=%s AND longitude=%s AND parameter_name=%s
                """, (lat, lon, parameter))
                
                latest_timestamp_row = cursor.fetchone()
                latest_timestamp = latest_timestamp_row['latest_timestamp']
                
                if not latest_timestamp:
                    return [] # No forecast data found

                # 2. Fetch all forecast entries associated with that latest run timestamp
                cursor.execute("""
                    SELECT forecast_date, mean_value, probability_above_threshold
                    FROM weather_forecasts
                    WHERE latitude=%s 
                      AND longitude=%s 
                      AND parameter_name=%s 
                      AND timestamp_generated=%s
                    ORDER BY forecast_date ASC
                """, (lat, lon, parameter, latest_timestamp))
                
                rows = cursor.fetchall()

        except RuntimeError:
            print("Skipping database fetch due to connection error.")
        except Exception as e:
            print(f"Database read error during get_weather_forecast: {e}")
        finally:
            if cursor:
                cursor.close()
            return rows       

db_manager = DatabaseManager()