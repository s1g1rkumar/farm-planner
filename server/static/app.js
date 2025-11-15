const API_BASE = "/api"; // Flask is running on the same domain/port
let TANK_HEIGHT_CM = 60.0;
// Consolidated data history for all sensors
let sensorDataHistory = [];
// Global Chart Instances
let soilChart = null;
let tempChart = null;
let humChart = null;
let tdsChart = null;
// NO DOUGHNUT CHART
// let waterDoughnutChart = null; 

const POLLING_INTERVAL_MS = 5000;
let isPollingActive = false;
let pollingTimeoutId = null;

// --- GLOBAL MAP VARIABLES ---
let myMap = null;
let currentMarker = null;
const DEFAULT_MAP_CENTER = [12.9551694, 77.5742917];
const DEFAULT_MAP_ZOOM = 3;
// --- END GLOBAL MAP VARIABLES ---

// ================== UTILITY FUNCTIONS ==================

/** Updates the header status bar and the persistent error bar. */
function updateStatus(message, isError = false) {
    const statusBar = document.getElementById("status-bar");
    const errorBar = document.getElementById("error-bar");
    
    if (statusBar) {
        const statusText = statusBar.querySelector(".status-text");
        
        if (statusText) {
            statusText.textContent = `Status: ${message}`;
        }
        
        // Remove old classes and add new one
        statusBar.classList.remove("connected", "error");
        if (isError) {
            statusBar.classList.add("error");
        } else if (message.includes("Connected")) {
            statusBar.classList.add("connected");
        }
    }

    if (errorBar) {
        console.log(errorBar);
        if (isError) {
            errorBar.textContent = `ERROR: ${message}`;
            errorBar.style.display = "block";
        } else if (message.includes("Connected")) {
            errorBar.style.display = "none"; // Hide error bar on success
        }
    }
}


/** Safely formats a sensor value, handling null or non-numeric inputs. */
function safeFormatSensorValue(value, unit = "", decimals = 1) {
    if (typeof value === "number" && !isNaN(value) && value !== null) {
        try {
            return `${value.toFixed(decimals)}${unit}`;
        } catch (e) {
            console.warn("Error calling toFixed on value:", value, e);
            return "N/A (Format Error)";
        }
    }
    return "N/A";
}

/** Fetches data from the specified API endpoint. */
async function apiFetch(endpoint, method = "GET", data = null) {
    const options = {
        method: method,
        headers: { "Content-Type": "application/json" },
    };
    if (data) {
        options.body = JSON.stringify(data);
    }

    try {
        const response = await fetch(`${API_BASE}${endpoint}`, options);
        if (!response.ok) {
            const error = await response
                .json()
                .catch(() => ({ error: `HTTP Error ${response.status}` }));
            throw new Error(error.error || `HTTP error! Status: ${response.status}`);
        }
        return response.json();
    } catch (error) {
        if (endpoint.indexOf("/state") === -1) {
            updateStatus(`API Error: ${error.message}`, true);
        }
        throw error;
    }
}

// ================== VISUALIZATION & RENDERING ==================

/**
 * Reusable function to initialize a standard line Chart.js instance.
 */
function initChart(canvasId, label, title, unit, color, max = 100) {
    const chartCanvas = document.getElementById(canvasId);
    if (!chartCanvas) {
        console.error(`CRITICAL ERROR: '${canvasId}' canvas not found in the DOM.`);
        return null;
    }
    const chartCtx = chartCanvas.getContext("2d");
    if (!chartCtx) {
        console.error(`CRITICAL ERROR: Could not get 2D context for ${canvasId}.`);
        return null;
    }

    // Create gradient
    const gradient = chartCtx.createLinearGradient(0, 0, 0, 300);
    gradient.addColorStop(0, color.replace(/, 1\)/, ", 0.4)"));
    gradient.addColorStop(1, color.replace(/, 1\)/, ", 0.0)"));


    return new Chart(chartCtx, {
        type: "line",
        data: {
            labels: [],
            datasets: [
                {
                    label: label,
                    data: [],
                    borderColor: color,
                    backgroundColor: gradient, // Use gradient
                    tension: 0.4, // Smoother curve
                    borderWidth: 2,
                    fill: true,
                    pointBackgroundColor: color,
                    pointRadius: 0, // Hide points
                    pointHoverRadius: 6, // Show on hover
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            scales: {
                y: {
                    beginAtZero: true,
                    max: max,
                    grid: { 
                        color: "#334155", // var(--bg-color-medium)
                        drawBorder: false,
                    },
                    title: { display: false }, // Hide Y-axis title
                    ticks: { 
                        color: "#94a3b8", // var(--text-muted)
                        font: { family: "'Inter', sans-serif" }
                    },
                },
                x: {
                    grid: { 
                        color: "#334155", // var(--bg-color-medium)
                    },
                    title: { display: false }, // Hide X-axis title
                    ticks: { 
                        color: "#94a3b8", // var(--text-muted)
                        font: { family: "'Inter', sans-serif" }
                    },
                },
            },
            plugins: {
                legend: { display: false },
                title: { display: false },
                tooltip: {
                    mode: 'index',
                    intersect: false,
                    backgroundColor: '#0f172a', // var(--bg-color-darkest)
                    titleColor: '#f1f5f9', // var(--text-primary)
                    bodyColor: '#cbd5e1', // var(--text-secondary)
                    borderColor: '#334155', // var(--bg-color-medium)
                    borderWidth: 1,
                    padding: 10,
                    caretSize: 6,
                    cornerRadius: 8,
                }
            },
            interaction: {
                mode: 'index',
                intersect: false,
            }
        },
    });
}


/**
 * Helper function to set data-driven status classes.
 */
function setIndicatorStatus(element, value, dangerThreshold, warningThreshold, goodThreshold) {
    if (!element) return;
    element.classList.remove("good", "warning", "danger");
    if (typeof value !== 'number' || value === null || isNaN(value)) {
        return; // No status if value is N/A
    }

    if (value < dangerThreshold) {
        element.classList.add("danger");
    } else if (value < warningThreshold) {
        element.classList.add("warning");
    } else if (value >= goodThreshold) {
        element.classList.add("good");
    }
}


/** Updates the sensor indicators and chart based on the latest state. */
function renderDashboard(state) {
    
    // --- UPDATED: STALE DATA CHECK ---
    let isStale = false;
    let localState = {}; // Start with an empty object

    if (state === null) {
        // --- THIS IS THE NEW LOGIC ---
        // API call failed, so data is definitely stale.
        isStale = true;
        // --- END NEW LOGIC ---
    } else {
        // API call succeeded, check the timestamp
        localState = { ...state }; // Copy the state
        const timestamp = state.last_update;

        if (timestamp) {
            const lastUpdateDate = new Date(timestamp);
            const now = new Date();
            const ageInSeconds = (now.getTime() - lastUpdateDate.getTime()) / 1000;
            
            if (ageInSeconds > 15) { 
                isStale = true;
                updateStatus(`Data STALE. Last update ${ageInSeconds.toFixed(0)}s ago`, true);
            }
        } else {
            isStale = true;
            updateStatus("Data is STALE. No timestamp received.", true);
        }
    }

    if (isStale) {
        localState.soil_moisture = null;
        localState.temperature = null;
        localState.humidity = null;
        localState.tds = null;
        localState.water_level_cm = null;
        localState.pump_status = "PUMP_OFF (STALE)"; // Force pump OFF
    }
    // --- END UPDATED CHECK ---


    // 1. Get Tank Height from Input Field
    const tankHeightInput = document.getElementById("tankHeight");
    if (tankHeightInput) {
        const match = tankHeightInput.value.match(/(\d+(\.\d+)?)/);
        if (match && parseFloat(match[0]) > 0) {
            TANK_HEIGHT_CM = parseFloat(match[0]);
        }
    }
    
    // 2. --- Professional Status String Generation (using localState) ---
    
    // Update Soil Indicator
    const soilValue = localState.soil_moisture;
    const soilElement = document.getElementById("soil-status");
    soilElement.textContent = safeFormatSensorValue(soilValue, "%", 1);
    // Logic: Danger < 30, Warning < 40, Good > 40
    setIndicatorStatus(soilElement.closest('.indicator'), soilValue, 30, 40, 40.1);

    // Update Temperature Indicator
    const tempValue = localState.temperature;
    const tempElement = document.getElementById("temp-status");
    tempElement.textContent = safeFormatSensorValue(tempValue, "°C", 1);
    // Logic: Good 15-30, Warning 30-35, Danger > 35
    const tempIndicator = tempElement.closest('.indicator');
    tempIndicator.classList.remove("good", "warning", "danger");
    if (typeof tempValue === 'number' && tempValue !== null && !isNaN(tempValue)) {
        if (tempValue > 35 || tempValue < 10) {
            tempIndicator.classList.add("danger");
        } else if (tempValue > 30 || tempValue < 15) {
            tempIndicator.classList.add("warning");
        } else {
            tempIndicator.classList.add("good");
        }
    }

    // Update Humidity Indicator
    const humValue = localState.humidity;
    const humElement = document.getElementById("hum-status");
    humElement.textContent = safeFormatSensorValue(humValue, "%", 1);
    // Logic: Good 40-70
    setIndicatorStatus(humElement.closest('.indicator'), humValue, 30, 40, 40.1);

    // Update TDS Indicator
    const tdsValue = localState.tds;
    const tdsElement = document.getElementById("tds-status");
    tdsElement.textContent = safeFormatSensorValue(tdsValue, " ppm", 0);
    // Logic: Good < 500, Warning 500-800, Danger > 800
    const tdsIndicator = tdsElement.closest('.indicator');
    tdsIndicator.classList.remove("good", "warning", "danger");
     if (typeof tdsValue === 'number' && tdsValue !== null && !isNaN(tdsValue)) {
        if (tdsValue > 800) {
            tdsIndicator.classList.add("danger");
        } else if (tdsValue > 500) {
            tdsIndicator.classList.add("warning");
        } else {
            tdsIndicator.classList.add("good");
        }
    }

    // Water Level Calculation
    let waterLevelPercent = 0;
    let waterLevelCM = 0;
    let waterStatusText_Sidebar = "N/A"; // Text for sidebar
    let waterStateValue = localState.water_level_cm; // Use localState

    if (
        typeof waterStateValue === "number" &&
        !isNaN(waterStateValue) &&
        waterStateValue !== null &&
        TANK_HEIGHT_CM > 0
    ) {
        waterLevelCM = TANK_HEIGHT_CM - waterStateValue;
        waterLevelPercent = (waterLevelCM / TANK_HEIGHT_CM) * 100;
        waterLevelPercent = Math.min(100, Math.max(0, waterLevelPercent));
        
        waterStatusText_Sidebar = `${waterLevelPercent.toFixed(1)}% (${waterLevelCM.toFixed(1)}cm)`;

        // Water level status
        const waterIndicator = document.getElementById("water-status").closest('.indicator');
        setIndicatorStatus(waterIndicator, waterLevelPercent, 15, 30, 30.1);

    } else {
        // Data is bad or stale
        setIndicatorStatus(document.getElementById("water-status").closest('.indicator'), 0, 15, 30, 30.1);
    }
    
    // Update sidebar water status
    document.getElementById("water-status").textContent = waterStatusText_Sidebar;
    
    // --- THIS IS THE FIX: UPDATE THE RECTANGULAR GAUGE ---
    const waterFillElement = document.getElementById("water-level-fill");
    const waterPercentElement = document.getElementById("water-tank-percent");
    const waterLabelElement = document.getElementById("water-tank-label");

    if (isStale) {
        waterFillElement.style.height = `0%`;
        waterPercentElement.textContent = `--%`;
        waterLabelElement.textContent = `Stale Data`;
    } else {
        waterFillElement.style.height = `${waterLevelPercent}%`;
        waterPercentElement.textContent = `${waterLevelPercent.toFixed(1)}%`;
        waterLabelElement.textContent = `Water Level`;
        
        // Color logic
        if (waterLevelPercent < 15) {
            waterFillElement.style.backgroundColor = 'var(--status-red)';
            waterPercentElement.style.color = 'var(--status-red)';
        } else if (waterLevelPercent < 30) {
            waterFillElement.style.backgroundColor = 'var(--status-orange)';
            waterPercentElement.style.color = 'var(--status-orange)';
        } else {
            waterFillElement.style.backgroundColor = 'var(--secondary-color)';
            waterPercentElement.style.color = 'var(--text-primary)';
        }
    }
    // --- END FIX ---
    
    // --- Professional Pump Status ---
    const pumpIndicator = document.getElementById("pump-indicator-wrapper");
    const pumpStatusSpan = document.getElementById("pump-status");
    const pumpStatus = localState.pump_status; 

    pumpStatusSpan.textContent = pumpStatus.startsWith("PUMP_ON") ? "PUMP_ON" : "PUMP_OFF";
    
    if (pumpStatus.startsWith("PUMP_ON")) {
        pumpIndicator.classList.add("PUMP_ON");
        pumpIndicator.classList.remove("PUMP_OFF");
    } else {
        pumpIndicator.classList.add("PUMP_OFF");
        pumpIndicator.classList.remove("PUMP_ON");
    }
    // --- End Pump Status ---

    // --- Update Sensor Chart History and Charts ---
    
    if ( !isStale &&
        typeof state.soil_moisture === "number" &&
        typeof state.temperature === "number" &&
        typeof state.humidity === "number" &&
        typeof state.tds === "number"
    ) {
        if (sensorDataHistory.length > 50) sensorDataHistory.shift(); 
        sensorDataHistory.push({
            soil: state.soil_moisture,
            temp: state.temperature,
            hum: state.humidity,
            tds: state.tds,
            time: localState.last_update ? new Date(localState.last_update).toLocaleTimeString() : "N/A",
        });
    }

    const validData = sensorDataHistory.filter((v) => v.soil !== undefined); 
    const chartData = validData.slice(-10);

    document.getElementById("trend-message").textContent = `Displaying last ${chartData.length} samples.`;

    if (soilChart && tempChart && humChart && tdsChart) {
        const labels = chartData.map((d) => d.time);

        soilChart.data.labels = labels;
        soilChart.data.datasets[0].data = chartData.map((d) => d.soil);
        soilChart.update('none');

        tempChart.data.labels = labels;
        tempChart.data.datasets[0].data = chartData.map((d) => d.temp);
        tempChart.update('none');

        humChart.data.labels = labels;
        humChart.data.datasets[0].data = chartData.map((d) => d.hum);
        humChart.update('none');

        tdsChart.data.labels = labels;
        tdsChart.data.datasets[0].data = chartData.map((d) => d.tds);
        tdsChart.update('none');
    }

    if (!isStale) {
        updateStatus(`Connected. Last update: ${localState.last_update || "N/A"}`, false);
    }
}


// ================== MAP FUNCTIONS (LEAFLET) ==================

/** Initializes the Leaflet map and sets up the click-to-pick functionality. */
function initMap() {
    const mapElement = document.getElementById("map");
    if (!mapElement) {
        console.error("Map element not found. Cannot initialize map.");
        return;
    }

    try {
        myMap = L.map("map", {
            center: DEFAULT_MAP_CENTER,
            zoom: DEFAULT_MAP_ZOOM,
            worldCopyJump: true,
        });
        window.myMap = myMap;

        // Add Tile Layer (using OpenStreetMap)
        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            attribution:
                '&copy; <a href="http://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        }).addTo(myMap);

        // Add default marker (using the default lat/lon inputs)
        updateMapMarker(
            parseFloat(document.getElementById("lat").value),
            parseFloat(document.getElementById("lon").value),
            "initial"
        );

        // Setup Click Listener
        myMap.on("click", function (e) {
            updateMapMarker(e.latlng.lat, e.latlng.lng, "click");
        });

        document.getElementById("map-status").textContent = "Status: map loaded.";
    } catch (e) {
        console.error("Leaflet Map Initialization Error:", e);
        document.getElementById("map-status").textContent =
            "Error loading map. Check Leaflet script/CSS.";
    }
}

/** Updates the marker position and the Lat/Lon input fields. */
function updateMapMarker(lat, lon, source = "manual") {
    // 1. Update Input Fields (and round coordinates for cleaner display)
    const latInput = document.getElementById("lat");
    const lonInput = document.getElementById("lon");
    if (!latInput || !lonInput) return;

    latInput.value = lat.toFixed(6);
    lonInput.value = lon.toFixed(6);

    // 2. Remove old marker
    if (currentMarker) {
        myMap.removeLayer(currentMarker);
    }

    // 3. Add new marker and pan/set view if clicked
    const latlng = [lat, lon];
    currentMarker = L.marker(latlng)
        .addTo(myMap)
        .bindPopup(`Picked: (lat, lon) = (${lat.toFixed(4)}, ${lon.toFixed(4)})`)
        .openPopup();

    if (source === "click") {
        // Pan the map to the new marker location
        myMap.setView(latlng, myMap.getZoom());
    }

    // 4. Update status bar
    document.getElementById(
        "map-status"
    ).textContent = `Status: Picked (lat, lon) = (${lat.toFixed(
        4
    )}, ${lon.toFixed(4)})`;
}

/** Zooms the map in or out. */
function zoomMap(direction) {
    if (myMap) {
        // direction is 1 for zoom in, -1 for zoom out
        if (direction > 0) {
            myMap.zoomIn();
        } else {
            myMap.zoomOut();
        }
    }
}
window.zoomMap = zoomMap; // Expose to HTML

/** Resets the map view to the default center and zoom. */
function resetMap() {
    if (myMap) {
        myMap.setView(DEFAULT_MAP_CENTER, DEFAULT_MAP_ZOOM);
        document.getElementById("map-status").textContent = "Status: map reset.";
    }
}
window.resetMap = resetMap; // Expose to HTML

// ================== API CALLS & EVENT HANDLERS ==================

/**
 * Initiates a self-correcting polling loop.
 */
async function startPollingLoop() {
    if (!isPollingActive) {
        return;
    }

    try {
        const state = await apiFetch("/state");
        renderDashboard(state); // Success case
        pollingTimeoutId = setTimeout(startPollingLoop, POLLING_INTERVAL_MS);
    } catch (e) {
        console.error("Polling failed. Retrying in 5 seconds...", e);
        
        // --- THIS IS THE FIX ---
        // Call renderDashboard with NULL to trigger stale logic
        renderDashboard(null); 
        // --- END FIX ---

        if (!document.getElementById("status-bar").classList.contains('error')) {
            updateStatus("Connection lost. Retrying...", true);
        }
        pollingTimeoutId = setTimeout(startPollingLoop, POLLING_INTERVAL_MS);
    }
}

/** Handles fetching NASA POWER data. */
async function handleFetchWeather() {
    updateStatus("Fetching NASA POWER data...", false);
    const lat = document.getElementById("lat").value;
    const lon = document.getElementById("lon").value;
    const token = document.getElementById("earthdataToken").value;
    const window = document.getElementById("forecastWindow").value;

    if (!lat || !lon) {
        updateStatus("Error: Latitude and Longitude are required.", true);
        return;
    }

    try {
        const result = await apiFetch("/weather/fetch", "POST", {
            lat,
            lon,
            token,
            window,
        });
        updateStatus(
            `Weather data fetched for: ${result.saved_params.join(", ")}`
        );
    } catch (e) {
        updateStatus("Weather fetch failed. See console.", true);
    }
}

/** Handles computing and displaying recommendations. */
async function handleGetRecommendations() {
    updateStatus("Computing recommendations...", false);
    const plant = document.getElementById("plantType").value;
    const window = document.getElementById("forecastWindow").value;
    const lat = document.getElementById("lat").value;
    const lon = document.getElementById("lon").value;

    try {
        const result = await apiFetch("/weather/recommend", "POST", {
            plant,
            window,
            lat,
            lon,
        });
        const outputElement = document.getElementById("recommendationsOutput");
        if (outputElement) {
            // Clean up HTML tags and replace line breaks
            outputElement.value = result.recommendation
                .replace(/<br>/g, "\n")
                .replace(/<[^>]*>/g, "");
        }
        updateStatus("Recommendations updated.");
    } catch (e) {
        updateStatus("Recommendation failed. See console.", true);
    }
}

/** Handles PDF report generation. */
async function handleGenerateReport() {
    updateStatus("Generating PDF report...", false);
    const lat = document.getElementById("lat").value;
    const lon = document.getElementById("lon").value;
    const plant = document.getElementById("plantType").value;

    try {
        const result = await apiFetch("/report/generate", "POST", {
            lat,
            lon,
            plant,
        });
        const linkDiv = document.getElementById("reportLink");
        if (linkDiv) {
            linkDiv.innerHTML = `<a href="${result.filepath}" target="_blank">📄 Download Generated Report</a>`;
        }
        updateStatus("Report generated successfully.");
    } catch (e) {
        updateStatus("Report generation failed. See console.", true);
    }
}

// ================== INITIALIZATION ==================

/**
 * Initial connection and setup.
 */
async function initialConnectAndSetup() {
    // 1. Initialize ALL Charts
    const gridColor = '#334155'; // var(--bg-color-medium)
    const textColor = '#94a3b8'; // var(--text-muted)
    
    // Update Chart.js defaults
    Chart.defaults.color = textColor;
    Chart.defaults.borderColor = gridColor;
    Chart.defaults.font.family = "'Inter', sans-serif";
    Chart.defaults.font.size = 12;
    Chart.defaults.plugins.legend.display = false; // Legend band kar do
    Chart.defaults.plugins.title.display = false; // Title band kar do
    Chart.defaults.maintainAspectRatio = false; // Aspect ratio band kar do

    // --- NO DOUGHNUT CHART INIT ---
    // waterDoughnutChart = initWaterDoughnutChart();

    soilChart = initChart(
        "soilMoistureChart",
        "Soil Moisture",
        "Live Soil Moisture Trends",
        "%",
        "rgba(34, 197, 94, 1)",  // var(--primary-color)
        100
    );

    tempChart = initChart(
        "airTempChart",
        "Temperature",
        "Air Temperature Trends",
        "°C",
        "rgba(245, 158, 11, 1)", // var(--status-orange)
        50 
    );

    humChart = initChart(
        "airHumidityChart",
        "Humidity",
        "Air Humidity Trends",
        "%",
        "rgba(59, 130, 246, 1)",  // var(--secondary-color)
        100
    );

    tdsChart = initChart(
        "tdsChart",
        "TDS/EC",
        "TDS Trends",
        "ppm",
        "rgba(239, 68, 68, 1)", // var(--status-red)
        1000
    );

    // 2. Initialize the Map
    initMap();

    // 3. Setup Event Listeners
    const recBtn = document.getElementById("getRecBtn");
    if (recBtn) recBtn.addEventListener("click", handleGetRecommendations);

    const reportBtn = document.getElementById("generateReportBtn");
    if (reportBtn) reportBtn.addEventListener("click", handleGenerateReport);
    
    // 4. Initial connection attempt (start polling)
    updateStatus("Attempting initial connection...", false); // No error

    try {
        const state = await apiFetch("/state");
        renderDashboard(state);
        updateStatus("Connected. Live monitoring started.", false); 

        // Start the continuous polling loop
        isPollingActive = true;
        startPollingLoop();
    } catch (e) {
        console.log(e.message,"this isbfd");
        // This will now be handled by the polling loop's catch block
        renderDashboard(null); // Show stale data immediately on load fail
        updateStatus(`Server failed to start. ${e.message || "Check IP/Port/Firewall."}`, true);
        console.error("Initial connection failed:", e);
        
        // Still try to poll, it might come online
        isPollingActive = true;
        startPollingLoop();
    }
}

// Start the setup when the DOM is fully loaded
document.addEventListener("DOMContentLoaded", initialConnectAndSetup);