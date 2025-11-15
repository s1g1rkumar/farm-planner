import datetime
import numpy as np
import requests
import math
import json
from typing import List, Tuple, Dict, Any, Optional

# --- SERVER CONFIG ---
# Use the correct base URL for daily data point retrieval
POWER_BASE_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"

# --- Utility Functions ---

def day_of_year(d: datetime.date) -> int:
    """Calculates the day of the year (1-366) for a given date."""
    return (d - datetime.date(d.year, 1, 1)).days + 1

def aggregate_to_monthly(hist_dates: List[datetime.date], hist_values: np.ndarray) -> Tuple[List[datetime.date], np.ndarray]:
    """
    Aggregates daily historical values (e.g., precipitation) into monthly totals.
    """
    if not hist_dates or hist_values.size == 0:
        return [], np.array([], dtype=float)

    # Create year-month tuples for grouping
    pairs = [(d.year, d.month) for d in hist_dates]
    unique = sorted(list(set(pairs)))
    
    monthly: List[float] = []
    centers: List[datetime.date] = []
    
    for yr, mo in unique:
        # Find indices belonging to the current year and month
        idx = [i for i, (y, m) in enumerate(pairs) if y == yr and m == mo]
        
        # Calculate the sum, safely handling NaNs
        total = np.nansum(hist_values[idx])
        
        monthly.append(float(total))
        # Use the 15th of the month as a representative center date
        centers.append(datetime.date(yr, mo, 15))
        
    return centers, np.array(monthly, dtype=float)

def compute_daily_forecast_from_hist(
    hist_dates: List[datetime.date], 
    hist_values: np.ndarray, 
    start_date: datetime.date, 
    ndays: int, 
    window: int = 7, 
    threshold: float = 1.0
) -> Dict[str, Any]:
    """
    Generates a simple statistical forecast (mean and probability) 
    for the next N days based on historical data for the same day of year +/- window.
    
    Returns: {'dates': dates, 'mean': means, 'prob': probs, 'nsamps': nsamps}
    """
    if hist_values.size == 0:
        return {'dates': [], 'mean': np.array([]), 'prob': np.array([]), 'nsamps': np.array([])}

    hist_doy = np.array([day_of_year(d) for d in hist_dates])
    future_dates = [start_date + datetime.timedelta(days=i) for i in range(ndays)]
    
    means = np.full(ndays, np.nan)
    probs = np.full(ndays, np.nan)
    nsamps = np.zeros(ndays, dtype=int)
    
    for k, fd in enumerate(future_dates):
        qdoy = day_of_year(fd)
        
        # Calculate circular difference for day of year (e.g., Dec 31 to Jan 1 is 1 day)
        diffs = np.abs(hist_doy - qdoy)
        diffs = np.minimum(diffs, 365 - diffs) # handles wrap-around
        
        mask = diffs <= window
        
        # Get samples from the historical data within the window
        samples = hist_values[mask]
        
        # Filter out NaN values (crucial for accurate stats)
        samples = samples[~np.isnan(samples)]
        
        nsamps[k] = len(samples)
        
        if len(samples) > 0:
            # Daily mean forecast
            means[k] = float(np.mean(samples))
            
            # Probability of exceeding a threshold (e.g., 1.0mm rain)
            probs[k] = float(np.sum(samples > threshold) / len(samples))
            
    return {'dates': future_dates, 'mean': means, 'prob': probs, 'nsamps': nsamps}


def _download_url_bytes(url: str, token: Optional[str] = None, timeout: int = 60) -> Tuple[Dict[str, Any], int]:
    """Handles HTTP request, error checking, and JSON parsing."""
    headers = {"User-Agent": "Farm-Monitor-App/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        
    try:
        response = requests.get(url, headers=headers, timeout=timeout)
        response.raise_for_status() # Raises HTTPError for bad status codes (4xx or 5xx)
        return response.json(), response.status_code
    
    except requests.exceptions.HTTPError as e:
        # 💥 CRITICAL FIX: Check if the response is JSON before trying to parse it as JSON
        # This prevents the nested JSONDecodeError when the API returns an HTML error page.
        error_msg = e.response.reason
        
        # Try to extract a specific error message if the content type suggests JSON
        if 'application/json' in e.response.headers.get('Content-Type', ''):
            try:
                error_data = e.response.json()
                error_msg = error_data.get('error', error_data.get('message', e.response.reason))
            except (json.JSONDecodeError, requests.exceptions.JSONDecodeError):
                # If we fail to decode JSON even though headers say JSON, use the status reason
                pass
        else:
            # If it's not JSON (i.e., HTML/text error page), use a generic error message
            error_msg = f"API returned non-JSON content. Status: {e.response.status_code}. Possible Token/Access error."
        
        raise Exception(f"HTTP Error {e.response.status_code}: {error_msg}") from e
    
    except requests.exceptions.RequestException as e:
        # This handles network/connection issues
        raise Exception(f"URL/Network Error: {e.__class__.__name__}: {e}") from e
    
    except json.JSONDecodeError:
        # This handles the case where the status code was 200 but the body was malformed
        raise Exception("Failed to decode JSON response from API. Received malformed data.")

def parse_power_json_to_series(j: Dict[str, Any], parameter_key: str) -> Tuple[List[datetime.date], np.ndarray]:
    """Extracts date and value series from the parsed NASA POWER JSON structure."""
    
    # 1. Access the parameter data safely
    try: 
        pdata = j['properties']['parameter'][parameter_key]
    except KeyError: 
        # Check if the requested key was just a fallback that didn't exist
        available_params = list(j.get('properties', {}).get('parameter', {}).keys())
        raise ValueError(f"Parameter key '{parameter_key}' not found in API response. Available: {', '.join(available_params)}")
    except Exception as e: 
        raise ValueError(f"Malformed JSON structure (missing 'properties' or 'parameter'): {e}")

    dates: List[datetime.date] = []
    vals: List[float] = []
    
    # 2. Iterate and parse the data (YYYYMMDD: Value)
    for k, v in sorted(pdata.items()):
        if len(k) != 8: continue # Skip metadata keys like 'ANN'
            
        try: 
            dt = datetime.date(int(k[:4]), int(k[4:6]), int(k[6:8]))
        except ValueError: 
            continue # Skip if date format is invalid
            
        try:
            val = float(v)
            # POWER API uses -999 for missing data; convert to NaN for NumPy
            if val == -999: 
                val = np.nan
        except (ValueError, TypeError): 
            val = np.nan # Handle non-numeric values
            
        dates.append(dt)
        vals.append(val)
        
    if not dates: 
        raise ValueError(f"No valid daily numeric date rows found in POWER JSON for parameter {parameter_key}")
        
    return dates, np.array(vals, dtype=float)


def choose_best_key_for_target(j: Dict[str, Any], desired_target: str) -> Optional[str]:
    """Intelligently finds the actual key used by the API for a requested parameter (e.g., 'Rain' -> 'PRECTOT')."""
    try: 
        keys = list(j['properties']['parameter'].keys())
    except Exception: 
        return None
        
    # --- Exact Match ---
    target_upper = desired_target.upper()
    for k in keys:
        if k.upper() == target_upper: return k

    # --- Fuzzy Match based on common meteorological terms ---
    target_lower = desired_target.lower()
    lower_keys = [k.lower() for k in keys]

    # Priority 1: Precipitation
    if 'prec' in target_lower or 'rain' in target_lower:
        for k in keys:
            if 'prec' in k.lower() or 'rain' in k.lower(): return k

    # Priority 2: Temperature
    if 't2m' in target_lower or 'temp' in target_lower:
        for k in keys:
            if 't2m' in k.lower() or 'temp' in k.lower(): return k
            
    # Priority 3: Wind Speed
    if 'ws' in target_lower or 'wind' in target_lower:
        for k in keys:
            if 'ws2m' in k.lower() or 'wind_speed' in k.lower(): return k
            
    # Fallback to Partial String Match
    for k in keys:
        if target_lower in k.lower(): return k
        
    return None


def fetch_power_json_with_fallback_and_key_mapping(
    lat: float, 
    lon: float, 
    desired_params: List[str], 
    start_yyyymmdd: str, 
    end_yyyymmdd: str, 
    token: Optional[str] = None, 
    timeout: int = 60,
    is_forecast: bool = False # 💥 ADDED: New flag to handle forecast logic
) -> Dict[str, Tuple[Optional[List[datetime.date]], Optional[np.ndarray]]]:
    """
    Fetches data for multiple parameters, ensuring key mapping and handling failures.
    
    Args:
        ...
        is_forecast: If True, switches to a community (RETScreen) that may provide 
                     more recent data, suitable for a short-term 'forecast' use case 
                     within the POWER API limitations.
    """
    
    out: Dict[str, Tuple[Optional[List[datetime.date]], Optional[np.ndarray]]] = {p: (None, None) for p in desired_params}
    
    # Consolidate parameters into one comma-separated string
    all_params_str = ",".join(desired_params)
    
    # 💥 MODIFIED: Determine the community based on the request type
    community = "AG" # Default for historical (Agroclimatology)
    # if is_forecast:
    #     # Switch community for near-real-time/short-term estimates
    #     # Note: NASA POWER's daily endpoint is primarily historical. RETScreen is the best 
    #     # compromise if we must use this API for near-future dates.
    #     community = "RETScreen" 
    
    url = (
        f"{POWER_BASE_URL}?"
        f"parameters={all_params_str}&"
        f"community={community}&"
        f"longitude={lon:.6f}&"
        f"latitude={lat:.6f}&"
        f"start={start_yyyymmdd}&"
        f"end={end_yyyymmdd}&"
        f"format=JSON&"
        f"header=true"
    )

    try:
        j_dict, _ = _download_url_bytes(url, token=token, timeout=timeout)
    except Exception as e:
        # Fundamental API call failed (e.g., Network, Authentication, etc.)
        raise Exception(f"Fundamental API Fetch Failed. Reason: {e}")

    # Process each requested parameter from the single response
    for p_req in desired_params:
        try:
            # Find the actual key in the response (e.g., requested 'T' might be 'T2M')
            key = choose_best_key_for_target(j_dict, p_req)
            if key is None:
                raise ValueError(f"Could not map requested parameter '{p_req}' to an actual API key.")
                
            dates, vals = parse_power_json_to_series(j_dict, key)
            out[p_req] = (dates, vals)
            
        except ValueError as e:
            # Parameter not available or parse error for a specific parameter
            print(f"Warning: Failed to process parameter {p_req}. Error: {e}")
            out[p_req] = (None, None)
        except Exception as e:
            # Other unexpected error during processing
            print(f"Error processing {p_req}: {e}")
            out[p_req] = (None, None)

    return out


def decide_pump(soil: float) -> Tuple[str, str]:
    """
    Determines the pump status based on soil moisture reading.
    
    Args:
        soil: Soil moisture reading (e.g., 0-100% or an analog value).
              Assuming 0-100% for this logic.
    
    Returns:
        A tuple: (Pump Status, Reason)
    """
    if soil < 50.0:
        return "PUMP_ON", "Soil moisture is critically low (< 50%)."
    elif soil >= 75.0:
        return "PUMP_OFF", "Soil moisture is high (>= 75%)."
    return "PUMP_OFF", "Soil moisture is stable (50% to 75%)."