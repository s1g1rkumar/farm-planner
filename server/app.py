import os
import datetime
import numpy as np
from flask import (
    Flask, 
    jsonify, 
    request, 
    send_from_directory, 
    render_template, 
    session,  
    redirect, 
    url_for   
)
from werkzeug.exceptions import BadRequest
import traceback
from functools import wraps 
# --- FIX: Import bcrypt for password hashing ---
import bcrypt 

# CUSTOM MODULES
from weather_utils import power_functions
from pdf_utils.report_generator import generate_pdf
from database.db_manager import db_manager


# --------------------------------
BASE_DIR = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__, static_folder='static', template_folder='templates') 
app.config['SECRET_KEY'] = 'dhgdfjjhfvh54635743nhfvjhjgy47687tguigkjg676451'


USER_STATES = {}
DEFAULT_STATE = {
    'soil_moisture': 0.0,
    'temperature': 0.0,
    'humidity': 0.0,
    'tds': 0,
    'water_level_cm': 10.0,
    'pump_status': 'PUMP_OFF',
    'last_update': datetime.datetime.now().isoformat(),
    'config': {'DEFAULT_TANK_CM': 60.0}
}


# --- ADDED: Login Required Decorator ---
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'logged_in' not in session:
            # If the request is for an API endpoint, return 401 Unauthorized
            if request.path.startswith('/api/'):
                return jsonify({"error": "Authentication required"}), 401
            # Otherwise, redirect to the login page
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


# -------------------------------- HELPER ----------------------------------------
def _validate_geo_data(data):
    """Validate latitude + longitude inputs."""
    try:
        lat = float(data.get("lat"))
        lon = float(data.get("lon"))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError()
        return lat, lon
    except:
        raise BadRequest("Invalid or missing 'lat' or 'lon'.")



# --------------------------- ESP32 SENSOR UPDATE ---------------------------
# (This route is NOT protected by login, as the ESP32 doesn't use sessions)
@app.route("/api/sensor/update/<username>", methods=["POST"])
def esp32_update_sensor(username):
    print("\n---- NEW ESP32 REQUEST ----")
    print("Identifier (Username):", username)
    print("RAW:", request.data)

    try:
        # 1. Look up User by Username (Ensure user exists)
        # Note: db_manager.get_user_credentials is used here only to verify the username exists.
        user_data = db_manager.get_user_credentials(username)
        
        if not user_data:
            return jsonify({"status": "ERROR", "message": f"User '{username}' not found"}), 404

        # 2. Get or initialize the user's specific state
        user_state = USER_STATES.get(username)
        if user_state is None:
             # Initialize a new state for this user
            user_state = DEFAULT_STATE.copy()
            USER_STATES[username] = user_state
        
        data = request.get_json(force=True, silent=True)
        if not data:
            return jsonify({"status": "ERROR", "message": "Invalid JSON"}), 400

        print("Parsed:", data)

        # 3. Update the user's specific state
        if "distance" in data:
            user_state["water_level_cm"] = float(data["distance"])
        if "soil" in data:
            user_state["soil_moisture"] = float(data["soil"])
        if "temperature" in data:
            user_state["temperature"] = float(data["temperature"])
        if "humidity" in data:
            user_state["humidity"] = float(data["humidity"])
        if "tds" in data:
            user_state["tds"] = int(data["tds"])
        
        # Update last_update timestamp and decide pump status based on new reading
        user_state["last_update"] = datetime.datetime.now().isoformat()
        pump_status, _ = power_functions.decide_pump(user_state["soil_moisture"])
        user_state["pump_status"] = pump_status

        # 4. Return the current command state for the device
        return jsonify({
            "status": "SUCCESS",
            "message": f"State Updated for user {username}",
            "pump_command": pump_status,
            "current_config": user_state.get('config', {})
        })

    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "ERROR", "message": str(e)}), 500


# --------------------------- LIVE STATE ---------------------------
@app.route("/api/state", methods=["GET"])
@login_required
def api_state():
    # 1. Get the username of the currently logged-in user from the session
    username = session.get('username')
    
    if not username:
        # Should be caught by @login_required, but safety check is good.
        return jsonify({"error": "No user session found"}), 401

    # 2. Fetch the current sensor state for this specific user/device from the global dictionary
    user_state = USER_STATES.get(username)
    
    if user_state is None:
        # If the user's device hasn't posted any data yet, return a 404
        return jsonify({"error": "No sensor data available for this user yet"}), 404
        
    # 3. Return the user-specific state
    return jsonify(user_state)


# --------------------------- USER REGISTRATION ---------------------------

@app.route("/register")
def register_page():
    """Serves the register.html page."""
    return render_template("register.html")


@app.route("/api/register", methods=["POST"]) 
def api_register():
    """Handles new user registration."""
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')

    if not username or not password:
        return jsonify({"success": False, "error": "Username and password are required"}), 400
    
   
    password_hash_bytes = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())
    password_hash = password_hash_bytes.decode('utf-8')
    
    # 2. Save to database
    try:
        success = db_manager.register_user(username, password_hash)
        
        if success:
            return jsonify({"success": True, "message": "User registered successfully"}), 201
        else:
            return jsonify({"success": False, "error": "Username already taken or database error"}), 409 # Conflict
            
    except RuntimeError:
        return jsonify({"success": False, "error": "Database connection failed, cannot register user"}), 503
    except Exception as e:
        traceback.print_exc()
        return jsonify({"success": False, "error": "An unexpected error occurred"}), 500

# --------------------------- USER LOGIN ---------------------------

@app.route("/login")
def login():
    """Serves the login.html page."""
    if 'logged_in' in session:
        return redirect(url_for('index'))
    return render_template("login.html")

@app.route("/api/login", methods=["POST"])
def api_login():
    """Handles the login form submission."""
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')

    if not username or not password:
        return jsonify({"success": False, "error": "Username and password are required"}), 400

    # 1. Fetch user credentials from DB
    user_data = db_manager.get_user_credentials(username)

    if user_data:
        # 2. Verify password hash
        stored_hash = user_data['password_hash']
        
        # Ensure the stored hash is in bytes format for bcrypt.checkpw
        if isinstance(stored_hash, str):
            stored_hash_bytes = stored_hash.encode('utf-8')
        else:
            stored_hash_bytes = stored_hash # Assume it's already bytes

        # Checkpw expects bytes for both password (encoded) and hash
        if bcrypt.checkpw(password.encode('utf-8'), stored_hash_bytes):
            session['logged_in'] = True
            session['username'] = username
            return jsonify({"success": True, "message": "Login successful"}), 200
        else:
            # General "Invalid credentials" message to prevent username enumeration
            return jsonify({"success": False, "error": "Invalid credentials"}), 401
    else:
        # User not found
        return jsonify({"success": False, "error": "Invalid credentials"}), 401

@app.route("/logout")
def logout():
    """Clears the session and redirects to login."""
    session.pop('logged_in', None)
    session.pop('username', None)
    return redirect(url_for('login'))


# --------------------------- UI HOME ---------------------------
# --- MODIFIED: Added @login_required ---
@app.route("/")
@login_required 
def index():
    # This now renders 'templates/index.html'
    return render_template("index.html")


MOCK_STATE = DEFAULT_STATE.copy() 

@app.route("/api/weather/fetch", methods=["POST"])
@login_required
def api_fetch_weather():
    try:
        data = request.get_json()
        lat, lon = _validate_geo_data(data)
        token = data.get("token")
        desired_params = ["T2M", "PRECTOT", "WS2M", "ALLSKY_SFC_SW_DWN"]
        start_date = datetime.date.today() - datetime.timedelta(days=365)
        end_date = datetime.date.today() - datetime.timedelta(days=2)
        start = start_date.strftime("%Y%m%d")
        end = end_date.strftime("%Y%m%d")

        history = power_functions.fetch_power_json_with_fallback_and_key_mapping(
            lat, lon, desired_params, start, end, token
        )

        if not history:
            return jsonify({"status": "FETCH_ERROR", "message": "NASA fetch failed"}), 502

        saved_params = db_manager.save_weather_history(history, lat, lon)
        return jsonify({"status": "SUCCESS", "saved_params": list(saved_params)})

    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "ERROR", "message": str(e)}), 500


# --------------------------- WEATHER RECOMMENDATION ---------------------------
# --- MODIFIED: Added @login_required ---
@app.route("/api/weather/recommend", methods=["POST"])
@login_required
def api_get_recommendations():
    try:
        data = request.get_json()
        lat, lon = _validate_geo_data(data)
        plant = data.get("plant", "Crop")
        forecast_window = int(data.get("window", 7))
        prcp_records = db_manager.get_weather_records(lat, lon, "PRECTOT")
        
        if not prcp_records:
            return jsonify({"status": "ERROR", "recommendation": "No rainfall data found"}), 404

        hist_dates = [r["date"] for r in prcp_records]
        hist_vals = np.array([r["value"] for r in prcp_records], float)

        forecast = power_functions.compute_daily_forecast_from_hist(
            hist_dates, hist_vals, datetime.date.today(),
            forecast_window, window=15, threshold=1.0
        )

        prob = forecast.get("prob")
        if isinstance(prob, np.ndarray) and prob.size > 0:
            total_precip = np.nansum(forecast["mean"])
            avg_prob = np.nanmean(prob) * 100
        else:
            total_precip = 0
            avg_prob = 0

        if total_precip < 10 and avg_prob < 30:
            final = "⚠️ Low rain → Heavy irrigation needed."
        elif total_precip > 30 and avg_prob > 60:
            final = "🌧 High rain expected → Stop irrigation."
        else:
            final = "🔸 Moderate rain → Normal irrigation."

        html = f"""
<h3>🌧 {plant} {forecast_window}-Day Rain Forecast</h3>
<p><b>Total Expected Rain:</b> {total_precip:.1f} mm<br>
<b>Rain Probability:</b> {avg_prob:.1f}%</p>
<h4>🌱 Recommendation</h4>
<p>{final}</p>
<h4>💧 Irrigation Advice</h4>
<ul>
  <li>Check soil moisture daily</li>
  <li>If below 50%, irrigate moderately</li>
  <li>Pause irrigation during heavy rain</li>
</ul>
"""
        return jsonify({"status": "SUCCESS", "recommendation": html})

    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "ERROR", "recommendation": str(e)}), 500


# --------------------------- PDF REPORT ---------------------------
# --- MODIFIED: Added @login_required ---
@app.route("/api/report/generate", methods=["POST"])
@login_required
def api_generate_report():
    try:
        data = request.get_json()
        lat, lon = _validate_geo_data(data)
        plant = data.get("plant", "Crop")
        records = db_manager.get_weather_records(lat, lon, "PRECTOT")
        
        if not records:
            return jsonify({"status": "ERROR", "filepath": ""}), 404

        hist_data = {
            "PRECTOT": ([r["date"] for r in records],
                        np.array([r["value"] for r in records], float))
        }
        
        # Get the user's specific sensor state for the report footer
        username = session.get('username')
        report_state = USER_STATES.get(username) or DEFAULT_STATE

        path = generate_pdf(BASE_DIR, lat, lon, plant, hist_data, report_state)
        filename = os.path.basename(path)
        return jsonify({"status": "SUCCESS", "filepath": f"/reports/{filename}"})

    except Exception as e:
        traceback.print_exc()
        return jsonify({"status": "ERROR", "message": str(e)}), 500


@app.route("/reports/<filename>")
def serve_report(filename):
    return send_from_directory(os.path.join(BASE_DIR, "reports"), filename)


# --------------------------- RUN SERVER ---------------------------
if __name__ == "__main__":
    # --- ADDED: Create 'templates' folder if not exists ---
    os.makedirs(os.path.join(BASE_DIR, "templates"), exist_ok=True)
    os.makedirs(os.path.join(BASE_DIR, "reports"), exist_ok=True)
    
    # --- Instructions to move index.html ---
    if not os.path.exists(os.path.join(BASE_DIR, "templates", "index.html")):
        if os.path.exists(os.path.join(BASE_DIR, "static", "index.html")):
            os.rename(
                os.path.join(BASE_DIR, "static", "index.html"),
                os.path.join(BASE_DIR, "templates", "index.html")
            )
            print("--- MOVED index.html from 'static' to 'templates' folder ---")

    
    app.run(host="0.0.0.0", port=8000, debug=True)