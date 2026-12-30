import React, { useEffect, useRef, useState, useCallback, useMemo } from 'react';
import mapboxgl from 'mapbox-gl';
import 'mapbox-gl/dist/mapbox-gl.css';
import { logMapInteraction } from '../utils/logger';
import { generateMultiAttributeDotDensity } from '../utils/DotDensityGenerator';
import { initializeDotDensityLayers } from '../utils/mapInitializer';
import { useMapLayers, formatStateName } from '../utils/mapUtils';
import { X } from "@phosphor-icons/react";

const COUNTY_HOUSEHOLDS_PER_DOT = 1000;

const PREDOMINANT_FUEL_LEGEND_ITEMS = [
    { label: 'Gas', color: '#7e57c2', color_name: 'purple', meaning: 'states where gas is the most common heating fuel' },
    { label: 'Electricity', color: '#26a69a', color_name: 'teal', meaning: 'states where electricity is the most common heating fuel' },
    { label: 'Oil', color: '#f57f17', color_name: 'orange', meaning: 'states where oil is the most common heating fuel' }
];

const COUNTY_TYPE_LEGEND_ITEMS = [
    { label: 'Rural Counties', color: '#ffee58', color_name: 'yellow', meaning: 'counties classified as rural' },
    { label: 'Urban Counties', color: '#ff8a65', color_name: 'light coral', meaning: 'counties classified as not rural' }
];

const DotDensityMap = ({ 
    focus = { type: null, states: [], county: null, city: null, highlightOnly: false },
    onFocusChange,
    dataset, 
    showSpatialClusters, 
    onSpatialClustersToggle,
    apiUrl, 
    isMapInteractive, 
    onMapClick, 
    showingCounties = false,
    onShowingCountiesChange,
    onAnnounce,
    onLegendChange,
    patternViewRequest = 0
}) => {
    const mapContainer = useRef(null);
    const map = useRef(null);
    const popup = useRef(null);
    // The focus effect also re-runs when county data loads; only announce when focus itself changes
    const lastAnnouncedFocus = useRef(null);
    const loadingCountiesFor = useRef(null);
    const [selectedDataset, setSelectedDataset] = useState('gas');
    const [geoData, setGeoData] = useState(null);
    const [isLoading, setIsLoading] = useState(false);
    const [layersInitialized, setLayersInitialized] = useState(false);

    const [countyData, setCountyData] = useState(null);
    
    const [dotDensityData, setDotDensityData] = useState(null);
    
    const [showPredominantFuelLegend, setShowPredominantFuelLegend] = useState(false);
    const [showRuralLegend, setShowRuralLegend] = useState(false);
    const datasets = {
        'gas': {
            name: 'Gas Heating Usage',
            breaks: [0, 1000, 2000, 3000, 4000, 5000],
            colors: ['#ffffcc', '#ffeda0', '#fed976', '#feb24c', '#fd8d3c', '#fc4e2a', '#e31a1c']
        }
    };

    const fuelTypes = {
        gas: {
            name: 'Gas Heating',
            label: 'Gas',
            color: '#7e57c2',
            colorName: 'purple',
            dotValue: 100000
        },
        electricity: {
            name: 'Electric Heating',
            label: 'Electricity',
            color: '#26a69a', 
            colorName: 'teal',
            dotValue: 100000
        },
        oil: {
            name: 'Oil Heating',
            label: 'Oil',
            color: '#f57f17',
            colorName: 'orange',
            dotValue: 100000
        }
    };

    const householdsPerDot = (fuel) => showingCounties ? COUNTY_HOUSEHOLDS_PER_DOT : fuel.dotValue;

    useEffect(() => {
        if (!onLegendChange) return;
        const legends = [{
            title: 'Heating Fuel Types',
            type: 'categorical',
            symbol: 'dot',
            items: Object.values(fuelTypes).map(fuel => ({
                label: fuel.label,
                color: fuel.color,
                color_name: fuel.colorName,
                meaning: `each dot represents ${householdsPerDot(fuel).toLocaleString('en-US')} households that use ${fuel.label.toLowerCase()} heating`
            }))
        }];
        if (showPredominantFuelLegend) {
            legends.push({ title: 'Predominant Heating Fuel', type: 'categorical', symbol: 'shading', items: PREDOMINANT_FUEL_LEGEND_ITEMS });
        }
        if (showRuralLegend) {
            legends.push({ title: 'County Type', type: 'categorical', symbol: 'shading', items: COUNTY_TYPE_LEGEND_ITEMS });
        }
        onLegendChange({ map_type: 'dot_density', legends });
    }, [showingCounties, showPredominantFuelLegend, showRuralLegend, onLegendChange]);

    // Replace utility functions with custom hook
    const {
        toggleLayerVisibility,
        toggleLayerSet,
        layerExists,
        sourceExists,
        removeLayersSafely,
        removeSourceSafely
    } = useMapLayers(map);

    //Define layer groups
    const stateLayers = ['state-base', 'state-borders', 'state-dot-density-layer'];
    const countyLayers = ['county-base', 'county-borders', 'county-dot-density-layer', 'county-highlight'];
    const statePatternLayers = ['state-choropleth'];
    const countyPatternLayers = ['county-choropleth'];
    


   // Fetch county data
    const fetchCountyData = async (stateName) => {
    try {
        setIsLoading(true);
        // Normalize state name input
        stateName = normalizeStateName(stateName);

        // Always request gas data to get all fuel types
        const datasetParam = 'gas';
        
        // Add the current dataset as a query parameter
        const response = await fetch(`${apiUrl}/api/counties/${stateName}?dataset=${datasetParam}`, {
            method: 'GET',
            headers: {
                'Accept': 'application/json',
                'Content-Type': 'application/json',
                'Origin': window.location.origin
            },
            credentials: 'include',
            mode: 'cors',
        });

        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }

        const data = await response.json();
        setCountyData(data);
        return data;
    } catch (error) {
        console.error('Error fetching county data:', error);
        return null;
    } finally {
        setIsLoading(false);
    }
    };
     // Create and update county map layers
    const visualizeCountyLayers = (data) => {
        if (!map.current || !map.current.isStyleLoaded() || !data) {
            return;
        }

        // Remove existing layers and source if they exist
        removeLayersSafely(countyLayers);
        removeLayersSafely(countyPatternLayers);
        removeSourceSafely('counties');
        removeSourceSafely('county-dot-density');

        //remove state highlight
        removeLayersSafely(['state-highlight']);

        // Add new source for counties
        map.current.addSource('counties', {
            type: 'geojson',
            data: data
        });

        // Generate county dot density data
        // Use a much smaller dot value for counties (1000 instead of 100,000)
        const countyDotData = generateMultiAttributeDotDensity(data, fuelTypes, COUNTY_HOUSEHOLDS_PER_DOT);
        
        // Add county dot density source
        map.current.addSource('county-dot-density', {
            type: 'geojson',
            data: countyDotData
        });
        
        // Add light grey county fills first (so they appear below the dots)
        map.current.addLayer({
            id: 'county-base',
            type: 'fill',
            source: 'counties',
            paint: {
                'fill-color': '#f0f0f0',  // Light grey
                'fill-opacity': 0.4  
            }
        });

        // Add rural/non-rural choropleth layer (initially hidden)
        map.current.addLayer({
            id: 'county-choropleth',
            type: 'fill',
            source: 'counties',
            paint: {
                'fill-color': [
                    'match',
                    ['get', 'rural'],
                    'Rural', '#ffee58',    
                    'Not rural', '#ff8a65',
                    '#CCCCCC'               // Grey for unknown
                ],
            },
            layout: {
                'visibility': 'none'  // Hidden by default
            }
        });
        
        // Add county dot density layer on top of the fills
        map.current.addLayer({
            id: 'county-dot-density-layer',
            type: 'circle',
            source: 'county-dot-density',
            paint: {
                'circle-radius': 1.5, // Smaller dots for county level
                'circle-color': ['get', 'color'],
                'circle-opacity': 0.8
            }
        });
        
        // Add county borders on top of everything
        map.current.addLayer({
            id: 'county-borders',
            type: 'line',
            source: 'counties',
            paint: {
                'line-color': '#cfd8dc',
                'line-width': 2,
                'line-opacity': 0.8
            }
        });
        
        // Hide the state-level dot density layer when showing counties
        toggleLayerSet(stateLayers, false);
    };

    // Add tooltips to county layers
    const setupCountyTooltips = () => {
        // Add mousemove handler for county base
        map.current.on('mousemove', 'county-base', (e) => {
            if (e.features.length > 0) {
                map.current.getCanvas().style.cursor = 'pointer';
                
                const feature = e.features[0];
                const countyName = feature.properties.county_name;
                const stateName = feature.properties.state_name;
                
                const gas = feature.properties.gas || 0;
                const electricity = feature.properties.electricity || 0;
                const oil = feature.properties.oil || 0;
                const isRural = feature.properties.rural ? 
                    (feature.properties.rural === 'Rural' ? 'Rural' : 'Urban') : 
                    'Unknown';
                
                const tooltipContent = `
                    <div class="text-xs font-semibold">${countyName} County, ${stateName}</div>
                    <div class="text-xs">County Type: ${isRural}</div>
                    <div class="text-xs">Gas: ${gas.toLocaleString()} households</div>
                    <div class="text-xs">Electricity: ${electricity.toLocaleString()} households</div>
                    <div class="text-xs">Oil: ${oil.toLocaleString()} households</div>
                `;
                
                const coordinates = e.lngLat;
                
                popup.current
                    .setLngLat(coordinates)
                    .setHTML(tooltipContent)
                    .addTo(map.current);
            }
        });
        
        map.current.on('mouseleave', 'county-base', () => {
            map.current.getCanvas().style.cursor = '';
            popup.current.remove();
        });
        
    };

    // Zoom to county level
    const zoomToCountyLevel = (data) => {
        // Zoom to the state's counties
        const bounds = new mapboxgl.LngLatBounds();
        data.features.forEach(feature => {
            if (feature.geometry && feature.geometry.coordinates) {
                if (feature.geometry.type === 'Polygon') {
                    // For Polygon, get the outer ring coordinates
                    feature.geometry.coordinates[0].forEach(coord => {
                        bounds.extend(coord);
                    });
                } else if (feature.geometry.type === 'MultiPolygon') {
                    // For MultiPolygon, iterate through each polygon
                    feature.geometry.coordinates.forEach(polygon => {
                        // Get the outer ring of each polygon
                        polygon[0].forEach(coord => {
                            bounds.extend(coord);
                        });
                    });
                }
            }
        });

        // Only fit bounds if we have valid coordinates
        if (!bounds.isEmpty()) {
            map.current.fitBounds(bounds, {
                padding: 100,
                duration: 1000,
                minZoom: 7
            });
        }
    };

    // Main function to display county layers
    const displayingCountyData = async (stateName) => {
        try {
            // Step 1: Fetch county data
            const data = await fetchCountyData(stateName);
            if (!data) return false;

            // Layers can't be added while the map is still loading or moving, so wait for it to settle
            if (!map.current.isStyleLoaded()) {
                await new Promise(resolve => map.current.once('idle', resolve));
            }

            // Step 2: Create and update map layers
            visualizeCountyLayers(data);
            
            // Step 3: Set up tooltips
            setupCountyTooltips();
            
            // Step 4: Zoom to county level
            zoomToCountyLevel(data);
            
            // Notify parent component about county view
            onShowingCountiesChange?.(true, stateName);

            return true;
        } catch (error) {
            console.error('Error displaying county layers:', error);
            return false;
        }
    };

    // Helper function to focus the map on a county
    const focusCountyOnMap = useCallback((countyName) => {
        if (!map.current || !countyData) return false;
        
        const countyFeature = countyData.features.find(f => 
            f.properties.county_name.toLowerCase() === countyName.toLowerCase()
        );
        
        if (countyFeature && map.current.getLayer('county-borders')) {
            // Remove existing highlight layer if it exists
            if (map.current.getLayer('county-highlight')) {
                map.current.removeLayer('county-highlight');
            }

            // Add a new highlight layer that sits on top
            map.current.addLayer({
                id: 'county-highlight',
                type: 'line',
                source: 'counties',
                paint: {
                    'line-color': '#000',
                    'line-width': 3,
                    'line-opacity': [
                        'case',
                        ['==', ['downcase', ['get', 'county_name']], countyName.toLowerCase()],
                        1,
                        0
                    ]
                }
            });

            
            // Return true if county was found and highlighted
            return true;
        }
        
        // Return false if county wasn't found or couldn't be highlighted
        return false;
    }, [countyData]);


    const fetchData = async () => {
        setIsLoading(true);
        try {
            // For Task2, use a special endpoint that returns all fuel types
            const endpoint = 'task2_state';
            
            const response = await fetch(`${apiUrl}/api/geojson/${endpoint}`, {
                method: 'GET',
                headers: {
                    'Accept': 'application/json',
                    'Content-Type': 'application/json',
                    'Origin': window.location.origin
                },
                credentials: 'include',
                mode: 'cors',
            });

            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }

            const data = await response.json();
            setGeoData(data);

            if (map.current) {
                const source = map.current.getSource('population');
                if (source) {
                    source.setData(data);
                } else {
                    console.error('Population source not found');
                }
            }
        } catch (error) {
            console.error('Error fetching data:', error);
        } finally {
            setIsLoading(false);
        }
    };

    const initializeLayers = () => {
        initializeDotDensityLayers(
            map.current,
            mapContainer.current,
            popup,
            fetchData
        );
    };

    // Initialize map
    useEffect(() => {
        if (mapContainer.current && !map.current) {
            try {
                const mapboxToken = window.ENV?.REACT_APP_MAPBOX_TOKEN || process.env.REACT_APP_MAPBOX_TOKEN;
                
                if (!mapboxToken) {
                    throw new Error('Mapbox token is missing');
                }

                mapboxgl.accessToken = mapboxToken;

                map.current = new mapboxgl.Map({
                    container: mapContainer.current,
                    style: 'mapbox://styles/mapbox/light-v10',
                    center: [-96, 37.8],
                    zoom: 4
                });

                // disable map rotation using right click + drag
                map.current.dragRotate.disable();

                // disable map rotation using touch rotation gesture
                map.current.touchZoomRotate.disableRotation();

                // Set up layers once when style loads
                map.current.once('style.load', () => {
                    initializeLayers();
                    setLayersInitialized(true);
                });

            } catch (error) {
                console.error('Map initialization error:', error);
            }
        }

        return () => {
            if (map.current) {
                map.current.remove();
                map.current = null;
            }
        };
    }, []);


    // Focus state on map
    const focusStateOnMap = useCallback((stateNames, announceChange = true) => {
        if (!map.current || !geoData) return false;
        
        // Normalize input to array
        const states = Array.isArray(stateNames) ? stateNames : [stateNames];
        
        // If no states provided, reset to default view
        if (states.length === 0) {
            map.current.flyTo({
                center: [-96, 37.8],
                zoom: 4,
                duration: 2000
            });
            return false;
        }
        
        // Gather the features for these states
        const features = states.map(stateName => {
            return geoData.features.find(f =>
                f.properties.state_name.toLowerCase() === stateName.toLowerCase()
            );
        }).filter(Boolean); // Remove any undefined features
        
        if (features.length === 0) {
            // No matching features found
            map.current.flyTo({
                center: [-96, 37.8],
                zoom: 4,
                duration: 2000
            });
            return false;
        }
        
        try {
            // Calculate bounds that include all states
            const bounds = new mapboxgl.LngLatBounds();
            
            features.forEach(feature => {
                if (feature.geometry && feature.geometry.coordinates) {
                    if (feature.geometry.type === 'Polygon') {
                        // For Polygon, get the outer ring coordinates
                        feature.geometry.coordinates[0].forEach(coord => {
                            if (Array.isArray(coord) && coord.length >= 2 && 
                                !isNaN(coord[0]) && !isNaN(coord[1])) {
                                bounds.extend(coord);
                            }
                        });
                    } else if (feature.geometry.type === 'MultiPolygon') {
                        // For MultiPolygon, iterate through each polygon
                        feature.geometry.coordinates.forEach(polygon => {
                            // Get the outer ring of each polygon
                            polygon[0].forEach(coord => {
                                if (Array.isArray(coord) && coord.length >= 2 && 
                                    !isNaN(coord[0]) && !isNaN(coord[1])) {
                                    bounds.extend(coord);
                                }
                            });
                        });
                    }
                }
            });
            
            // Only fit bounds if we have valid coordinates
            if (!bounds.isEmpty()) {
                map.current.fitBounds(bounds, {
                    padding: 100,
                    duration: 1000,
                    maxZoom: showingCounties ? 7 : (states.length > 1 ? 7 : 5)// Use different max zoom based on number of states
                });
                
                // Create a case-insensitive filter for all focused states
                const stateFilter = [
                    'in',
                    ['downcase', ['get', 'state_name']],
                    ['literal', states.map(s => s.toLowerCase())]
                ];
                
                // Show state map layers if they were hidden
                toggleLayerSet(stateLayers, true);
                
                // Highlight only the desired states
                if (map.current.getLayer('state-highlight')) {
                    map.current.removeLayer('state-highlight');
                }
    
                // Add a new highlight layer that sits on top
                map.current.addLayer({
                    id: 'state-highlight',
                    type: 'fill',
                    source: 'population',
                    paint: {
                        'fill-color': '#4dd0e1',
                        'fill-opacity': [
                            'case',
                            stateFilter,
                            0.2,
                            0
                        ]
                    }
                });
                
                // Announce the change if requested
                if (announceChange) {
                    if (states.length > 1) {
                        onAnnounce?.(`Now comparing ${states.map(formatStateName).join(' and ')}`);
                    } else {
                        onAnnounce?.(`Now focused on ${formatStateName(states[0])} state`);
                    }
                }
                
                return true;
            } else {
                console.warn('No valid coordinates found for bounds');
                return false;
            }
        } catch (error) {
            console.error('Error setting bounds:', error);
            return false;
        }
    }, [geoData, toggleLayerVisibility, isMapInteractive, onAnnounce]);

    // Update effect to handle focused states/counties/cities
    useEffect(() => {
        // if (!map.current || !layersInitialized || !geoData) return;
        // if (!isMapInteractive) {
        //     return;
        //   }

        const focusChanged = lastAnnouncedFocus.current !== focus;
        lastAnnouncedFocus.current = focus;

        // 2. Handle city focus
        if (focus.type === 'city' && focus.city) {
            // Fly to the city
            const { name, state, coordinates } = focus.city;

            map.current.flyTo({
                center: coordinates,
                zoom: 10,
                duration: 2000
            });
            // Clear county layers, turn on state layers
            toggleLayerSet(stateLayers, true);
            toggleLayerSet(countyLayers, false);
                        //clear state/county focus
            onFocusChange({
                type: null,
                states: [],
                county: null,
                city: focus.city,
                highlightOnly: false
            });

            onAnnounce?.(`Now focused on ${name}, ${state}`);

            return;
        }
        
        // 4. Handle county focus
        if (focus.type === 'county' && focus.county) {
            // Hide state layers
            toggleLayerSet(stateLayers, false);
            // Make sure we have a valid state in the states array
            const stateName = focus.states && focus.states.length > 0 ? focus.states[0] : null;
            const countyName = focus.county;
            
            toggleLayerSet(countyLayers, true);
            
            // Check if we already have county data for this state
            const loadedState = countyData?.features[0]?.properties.state_name;
            const hasCountyData = loadedState?.toLowerCase() === stateName?.toLowerCase() && sourceExists('counties');
            
            if (hasCountyData) {
                // We already have county data, just highlight the focused county
                const highlighted = focusCountyOnMap(countyName);
                
                if (highlighted && focusChanged) {
                    onAnnounce?.(`Now focused on ${countyName}, ${stateName}`);
                }
            } else if (loadingCountiesFor.current !== stateName) {
                // We need to display county data first
                // This will fetch the data and set up the layers
                // This effect re-runs while the counties load, so only start one load per state
                loadingCountiesFor.current = stateName;
                displayingCountyData(stateName).then(() => {
                    setTimeout(() => {
                        focusCountyOnMap(countyName);
                        onAnnounce?.(`Now focused on ${countyName}, ${stateName}`);
                    }, 500);
                }).catch(err => console.error('Failed to load county data:', err))
                    .finally(() => {
                        if (loadingCountiesFor.current === stateName) loadingCountiesFor.current = null;
                    });
            }
        }
        
        // 5. Handle state focus
        else if (focus.type === 'state' || focus.type === 'compare') {
            // Use the enhanced focusStateOnMap function
            focusStateOnMap(focus.states, focusChanged);
        }
    }, [
        focus, 
        layersInitialized, 
        geoData, 
        countyData, 
        datasets, 
        selectedDataset, 
        toggleLayerVisibility, 
        toggleLayerSet,
        sourceExists, 
        countyLayers,
        focusCountyOnMap,
        focusStateOnMap,
        displayingCountyData,
        isMapInteractive,
        onAnnounce,
        stateLayers
    ]);

    // Add helper function at the top level of the component
    const normalizeStateName = (state) => {
        if (Array.isArray(state)) {
            return state[0];  // Take first state if array
        }
        return state;
    };

    // Find adjacent states
    const findAdjacentStates = useCallback((stateName) => {
        if (!geoData) return null;

        // Normalize state name input
        stateName = normalizeStateName(stateName);
        
        const currentState = geoData.features.find(
            f => f.properties.state_name.toLowerCase() === stateName.toLowerCase()
        );
        if (!currentState) return null;

        // Get neighbors from properties
        const neighbors = currentState.properties.neighbors_;
        if (!Array.isArray(neighbors)) {
            console.error('Invalid neighbors data for', stateName);
            return {
                north: null,
                south: null,
                west: null,
                east: null
            };
        }

        // Create adjacency object from neighbors array
        // neighbors_ array is ordered as [north, south, east, west]
        const adjacentStates = {
            north: neighbors[0] || null,
            south: neighbors[1] || null,
            west: neighbors[2] || null,
            east: neighbors[3] || null
        };

        return adjacentStates;
    }, [geoData]);

    // Function to find adjacent counties using neighbors data
    const findAdjacentCounties = useCallback((countyName) => {
        if (!countyData) return null;

        const currentCounty = countyData.features.find(
            f => f.properties.county_name.toLowerCase() === countyName.toLowerCase()
        );
        if (!currentCounty) return null;

        // Get neighbors from properties
        const neighbors = currentCounty.properties.neighbors_;
        if (!Array.isArray(neighbors)) {
            console.error('Invalid neighbors data for county:', countyName);
            return {
                north: null,
                south: null,
                west: null,
                east: null
            };
        }

        // Create adjacency object from neighbors array
        const adjacentCounties = {
            north: neighbors[0] || null,
            south: neighbors[1] || null,
            west: neighbors[2] || null,
            east: neighbors[3] || null
        };

        return adjacentCounties;
    }, [countyData]);

    // Add resetToStateView function
    const resetToStateView = useCallback(() => {
        if (map.current) {
            // Clean up county layers
            removeLayersSafely(countyLayers);
            removeSourceSafely('counties');
            removeSourceSafely('county-dot-density');
            //remove county highlight
            removeLayersSafely(['state-highlight']);
            
            // Reset to US view
            map.current.fitBounds([
                [-125.0, 24.0], // Southwest coordinates
                [-66.0, 50.0]   // Northeast coordinates
            ], {
                padding: 100,
                duration: 1000
            });
            
            // Show state layers again
            toggleLayerSet(stateLayers, true);
            
            // Reset state
            setCountyData(null);
            
            // Reset focus
            onFocusChange({
                type: null,
                states: [],
                county: null,
                city: null,
                highlightOnly: false
            });
            
             // Notify parent component only
             onShowingCountiesChange?.(false, null);
            
            if (isMapInteractive) {
                onAnnounce?.('Returned to national view');
            }
        }
    }, [map, removeLayersSafely, removeSourceSafely, toggleLayerSet, stateLayers, onShowingCountiesChange, onFocusChange, isMapInteractive, onAnnounce, countyLayers]);

    // Add effect to update the focused state highlight
    useEffect(() => {
        if (map.current && layersInitialized && focus?.type) {
            //turn off county layers
            toggleLayerSet(countyLayers, false);
            // Create a filter for the current focused state
            const focusFilter = ['==', 
                ['get', 'state_name'], 
                focus.states?.[0] || ''
            ];

            // Update the state borders layer to highlight only the focused state
            map.current.setPaintProperty('state-borders', 'line-opacity', [
                'case',
                focusFilter,
                1,
                0.5
            ]);
            // map.current.setPaintProperty('state-borders', 'line-color', '#3b4252');
            // map.current.setPaintProperty('state-borders', 'line-width', 2);
            // map.current.setLayoutProperty('state-borders', 'line-cap', 'round');
        } else if (map.current && layersInitialized) {
            //turn off county layers
            toggleLayerSet(countyLayers, false);
            // Reset the highlight when no state is focused
            // map.current.setPaintProperty('state-borders', 'line-opacity', 0);
            // map.current.setPaintProperty('state-borders', 'line-color', '#ccc');
            // map.current.setLayoutProperty('state-borders', 'line-cap', 'butt');
        }
    }, [focus, layersInitialized]);

    // Add effect to clear county focus when state changes
    useEffect(() => {
        if (focus?.type === 'state' && focus?.county) {
            onFocusChange({
                ...focus,
                type: null,
                county: null,
                city: null,
                highlightOnly: false
            });
        }
    }, [focus, onFocusChange]);


    useEffect(() => {
        if (!map.current || !geoData) return;
    
        // Show patterns based on current view
        if (showSpatialClusters) {
            // For county level view
            if (showingCounties) {
                // Show county level pattern layer
                toggleLayerVisibility('county-choropleth', true);

                            if (map.current.getLayer('state-highlight')) {
                map.current.removeLayer('state-highlight');
            }


                //hide state level pattern layer
                toggleLayerVisibility('state-choropleth', false);
                
                // Show rural legend, hide fuel legend
                setShowRuralLegend(true);
                setShowPredominantFuelLegend(false);
            }
            // For state level view
            else {
                // Hide county choropleth if it exists
                if (map.current.getLayer('county-choropleth')) {
                    map.current.setLayoutProperty('county-choropleth', 'visibility', 'none');
                }
                
                // Show predominant fuel layer
                if (!map.current.getLayer('predominant-fuel')) {
                    map.current.addLayer({
                        id: 'predominant-fuel',
                        type: 'fill',
                        source: 'population',
                        paint: {
                            'fill-color': [
                                'match',
                                ['get', 'main_fuel'],
                                'gas','#7e57c2', 
                                'electricity','#26a69a',
                                'oil','#f57f17',
                                '#cccccc'   
                            ],
                            'fill-opacity': 0.2
                        }
                    }, 'state-dot-density-layer');
                } else {
                    map.current.setLayoutProperty('predominant-fuel', 'visibility', 'visible');
                }
                
                // Show fuel legend, hide rural legend
                setShowPredominantFuelLegend(true);
                setShowRuralLegend(false);
            }
        } 
        // When patterns are off, hide all pattern layers
        else {
            // Hide predominant fuel layer
            if (map.current.getLayer('predominant-fuel')) {
                map.current.setLayoutProperty('predominant-fuel', 'visibility', 'none');
            }
    
            // Hide county level pattern layer
            if (map.current.getLayer('county-choropleth')) {
                map.current.setLayoutProperty('county-choropleth', 'visibility', 'none');
            }
            
            // Show dot density layer
            if (map.current.getLayer('state-dot-density-layer')) {
                map.current.setLayoutProperty('state-dot-density-layer', 'visibility', 'visible');
            }
            
            // Hide all legends
            setShowPredominantFuelLegend(false);
            setShowRuralLegend(false);
        }
    }, [showSpatialClusters, geoData, focus, showingCounties]);

    // Pattern questions cover the whole map at state level, or the whole focused state at county level
    useEffect(() => {
        if (!patternViewRequest || !map.current) return;
        if (showingCounties && countyData) {
            zoomToCountyLevel(countyData);
        } else {
            map.current.flyTo({
                center: [-96, 37.8],
                zoom: 4,
                duration: 2000
            });
        }
    }, [patternViewRequest]);

    // Dot density data generation
    useEffect(() => {
        if (geoData && geoData.features && geoData.features.length > 0) {
            const dotData = generateMultiAttributeDotDensity(geoData, fuelTypes);
            setDotDensityData(dotData);
        }
    }, [geoData, apiUrl]);

    // Add the dot density layer
    useEffect(() => {
        // Only proceed if we have both the map initialized and dot data
        if (dotDensityData && map.current && layersInitialized) {
            // Check if source already exists
            if (!map.current.getSource('dot-density')) {
                map.current.addSource('dot-density', {
                    type: 'geojson',
                    data: dotDensityData
                });
            } else {
                map.current.getSource('dot-density').setData(dotDensityData);
            }
            
            // Add layer if it doesn't exist - using data-driven styling for colors
            if (!map.current.getLayer('state-dot-density-layer')) {
                map.current.addLayer({
                    id: 'state-dot-density-layer',
                    type: 'circle',
                    source: 'dot-density',
                    paint: {
                        'circle-radius': 2,
                        'circle-color': ['get', 'color'], // Use the color property from each point
                        'circle-opacity': 0.8
                    }
                }, 'state-borders'); // Make sure it's above other layers
            }
            
            // Hide the choropleth layer
            toggleLayerVisibility('state-choropleth', false);

            // Add mousemove handler for dot density layer
            map.current.on('mousemove', 'state-dot-density-layer', (e) => {
                if (e.features.length > 0) {
                    map.current.getCanvas().style.cursor = 'pointer';
                    
                    const feature = e.features[0];
                    const state = feature.properties.state || 'Unknown State';
                    const attribute = feature.properties.attribute || 'Unknown';
                    
                    const tooltipContent = `
                        <div class="text-xs font-semibold">${state}</div>
                        <div class="text-xs">Fuel type: ${attribute}</div>
                    `;
                    
                    const coordinates = e.lngLat;
                    
                    popup.current
                        .setLngLat(coordinates)
                        .setHTML(tooltipContent)
                        .addTo(map.current);
                }
            });
            
            map.current.on('mouseleave', 'state-dot-density-layer', () => {
                map.current.getCanvas().style.cursor = '';
                popup.current.remove();
            });
        }
    }, [dotDensityData, layersInitialized]);

    // Add a cleanup effect to remove the dot density layer when component unmounts
    useEffect(() => {
        return () => {
            if (map.current && map.current.getLayer('state-dot-density-layer')) {
                map.current.removeLayer('state-dot-density-layer');
                if (map.current.getSource('dot-density')) {
                    map.current.removeSource('dot-density');
                }
            }
        };
    }, []);

    // Update the local state with the prop
    useEffect(() => {
        setSelectedDataset(dataset);
    }, [dataset]);

    // Keyboard navigation
    useEffect(() => {
        const handleKeyDown = (e) => {
            if (!isMapInteractive) return;

            // Handle initial focus
            if (e.key === 'Tab') {
                e.preventDefault();
                
                // Check if we have a city focus, regardless of focus.type
                if (focus.city) {
                    // Make sure we have the state property and it's not empty
                    if (focus.city.state) {
                        // Update focus to the city's state
                        onFocusChange({
                            type: 'state',
                            states: [focus.city.state],
                            county: null,
                            city: null,
                            highlightOnly: false
                        });
                        
                        if (isMapInteractive) {
                            onAnnounce?.(`Now focused on ${focus.city.state} state`);
                            focusStateOnMap(focus.city.state);
                        }
                    } else {
                        console.error('City state information is missing:', focus.city);
                    }
                } else if (!focus.type) {
                    // Default focus when no focus exists
                    onFocusChange({
                        type: 'state',
                        states: ['Kansas'],
                        county: null,
                        city: null,
                        highlightOnly: false
                    });
                    
                    if (isMapInteractive) { 
                        onAnnounce?.(`Now focused on Kansas state`);
                        focusStateOnMap('Kansas');
                    }
                } else if (showingCounties && !focus.county) {
                    const firstCounty = countyData?.features[0]?.properties.county_name;
                    if (firstCounty) {
                        onFocusChange({
                            ...focus,
                            type: 'county',
                            county: firstCounty
                        });
                        
                        if (isMapInteractive) {
                            onAnnounce?.(`Now focused on ${firstCounty} county`);
                            focusCountyOnMap(firstCounty);
                        }
                    }
                }
            }

            // Handle arrow key navigation
            if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) {
                e.preventDefault();
                
                // If we're focused on a city, show message to press Tab first
                if (focus.type === 'city') {
                    if (isMapInteractive) {
                        onAnnounce?.(`Press Tab to focus on a state before using arrow keys`);
                    }
                    return;
                }
                
                const normalizedState = normalizeStateName(focus.states[0]);
                if (!normalizedState || (focus.type === 'county' && !focus.county)) {
                    if (isMapInteractive) {
                        onAnnounce?.(`Press Tab to focus on a state before using arrow keys`);
                    }
                    return;
                }

                const direction = {
                    'ArrowUp': 'north',
                    'ArrowDown': 'south',
                    'ArrowLeft': 'west',
                    'ArrowRight': 'east'
                }[e.key];

                if (focus.type === 'county' && focus.county) {
                    // County-level navigation
                    const adjacentCounties = findAdjacentCounties(focus.county);
                    const nextCounty = adjacentCounties?.[direction];

                    if (nextCounty) {
                        onFocusChange({
                            ...focus,
                            county: nextCounty
                        });
                        if (isMapInteractive) {
                            onAnnounce?.(`Now focused on ${nextCounty} county`);
                            focusCountyOnMap(nextCounty);
                        }
                    } else {
                        onFocusChange({
                            ...focus,
                            county: focus.county,
                            noNeighbor: direction
                        });
                        // Don't call focusCountyOnMap here as it's already focused
                        if (isMapInteractive) {
                            onAnnounce?.(`There is no county ${direction} of ${focus.county}`);
                        }
                    }
                } else {
                    // State-level navigation
                    const adjacentStates = findAdjacentStates(normalizedState);
                    const nextState = adjacentStates?.[direction];

                    if (nextState) {
                        onFocusChange({
                            type: 'state',
                            states: [nextState],
                            county: null,
                            city: null,
                            highlightOnly: false
                        });
                        if (isMapInteractive) {
                            onAnnounce?.(`Now focused on ${nextState} state`);
                            focusStateOnMap(nextState);
                        }
                    } else {
                        onFocusChange({
                            type: 'state',
                            states: [normalizedState],
                            county: null,
                            city: null,
                            highlightOnly: false,
                            noNeighbor: direction
                        });
                        if (isMapInteractive) {
                            onAnnounce?.(`There is no state ${direction} of ${normalizedState}`);
                        }
                    }
                }
            }

            // Handle zoom in to counties
            if ((e.key === '=' || e.key === '+') && focus.states[0]) {
                e.preventDefault();
                if (!showingCounties) {
                    displayingCountyData(focus.states[0]);
                    if (isMapInteractive) {
                        onAnnounce?.(`Showing counties in ${formatStateName(focus.states[0])}. Press Tab to focus on a county.`);
                    }
                }
            }

            // Handle zoom out from counties or states
            if (e.key === '-') {
                e.preventDefault();
                if (showingCounties) {
                    onShowingCountiesChange(false);
                    setCountyData(null);
                    
                    if (focus.type === 'county') {
                        const stateFocus = {
                            type: 'state',
                            states: [focus.states[0]],
                            county: null,
                            city: null,
                            highlightOnly: false
                        };
                        // Announced below as "Returned to state view"
                        lastAnnouncedFocus.current = stateFocus;
                        onFocusChange(stateFocus);
                    }
                    
                    // Clean up county layers
                    if (map.current) {
                        removeLayersSafely(countyLayers);
                        removeSourceSafely('counties');
                        removeSourceSafely('county-dot-density');

                        // Show state layers
                        toggleLayerSet(stateLayers, true);
                        
                        // Show state-level patterns again if they were visible
                        if (showSpatialClusters) {
                            toggleLayerSet(statePatternLayers, true);
                        }
                    }
                    
                    focusStateOnMap(focus.states[0]);
                    if (isMapInteractive) {
                        onAnnounce?.(`Returned to state view, focused on ${formatStateName(focus.states[0])}`);
                    }
                } else if (focus.type === 'state') {
                    // If we're at state level, reset to national view
                    resetToStateView();
                }
            }
        };

        window.addEventListener('keydown', handleKeyDown);
        return () => window.removeEventListener('keydown', handleKeyDown);
    }, [
        isMapInteractive,
        focus,
        showingCounties,
        countyData,
        findAdjacentStates,
        findAdjacentCounties,
        focusStateOnMap,
        focusCountyOnMap,
        onFocusChange,
        normalizeStateName,
        showSpatialClusters,
        onShowingCountiesChange,
        toggleLayerVisibility,
        toggleLayerSet,
        countyLayers,
        statePatternLayers,
        removeLayersSafely,
        removeSourceSafely,
        resetToStateView  // Add resetToStateView to dependencies
    ]);

    // Handle map interaction focus
    useEffect(() => {
        if (isMapInteractive && mapContainer.current) {
            // Focus on the map container when map interaction is enabled
            mapContainer.current.focus();
        } else if (!isMapInteractive && mapContainer.current) {
            // Remove focus when map interaction is disabled
            mapContainer.current.blur();
        }
    }, [isMapInteractive]);

    // Track map viewport
    useEffect(() => {
        if (map.current) {
            // Store map viewport in window for access by other components
            window.mapZoomLevel = map.current.getZoom();
            window.mapCenter = map.current.getCenter();
            window.mapBounds = map.current.getBounds();
            
            // Set up event listeners for map interactions
            map.current.on('zoomend', () => {
                try {
                    window.mapZoomLevel = map.current.getZoom();
                    window.mapCenter = map.current.getCenter();
                    window.mapBounds = map.current.getBounds();
                    
                    // Log the map interaction
                    logMapInteraction(
                        'zoom', 
                        {
                            zoom: map.current.getZoom(),
                            center: map.current.getCenter(),
                            bounds: map.current.getBounds()
                        },
                        focus.states[0],
                        focus.county,
                        'map'
                    ).catch(err => console.error('Failed to log map interaction:', err));
                } catch (error) {
                    console.error('Error in zoom event handler:', error);
                }
            });
            
            map.current.on('moveend', () => {
                window.mapZoomLevel = map.current.getZoom();
                window.mapCenter = map.current.getCenter();
                window.mapBounds = map.current.getBounds();
                
                // Log the map interaction if it's not from a zoom
                if (!map.current._zooming) {
                    logMapInteraction(
                        'pan', 
                        {
                            zoom: map.current.getZoom(),
                            center: map.current.getCenter(),
                            bounds: map.current.getBounds()
                        },
                        focus.states[0],
                        focus.county,
                        'map'
                    );
                }
            });
        }
    }, [map.current]);


    return (
        <div className="relative h-full " role="presentation">
            <div 
                ref={mapContainer} 
                className="h-full" 
                role="application"
                aria-label="Interactive map of United States heating fuel usage"
                tabIndex="0"
                onClick={() => {
                    // Only change focus if it's not already on map
                    if (!isMapInteractive) {
                        onMapClick();
                    }
                }}
            />

            {/* Loading Dialog - Show when map is not initialized or layers not ready */}
            {(!map.current || !layersInitialized) && (
                <div className="absolute inset-0 flex items-center justify-center bg-black bg-opacity-30">
                    <div className="bg-white p-4 rounded-lg shadow-lg">
                        <div className="flex items-center space-x-3">
                            <svg className="animate-spin h-5 w-5 text-teal-500" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4"></circle>
                                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                            </svg>
                            <span className="text-gray-700">Initializing map...</span>
                        </div>
                    </div>
                </div>
            )}

            {/* Loading dialog for data fetching */}
            {isLoading && (
                <div className="absolute inset-0 flex items-center justify-center bg-black bg-opacity-30">
                    <div className="bg-white p-4 rounded-lg shadow-lg">
                        <div className="flex items-center space-x-3">
                            <svg className="animate-spin h-5 w-5 text-teal-500" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4"></circle>
                                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                            </svg>
                            <span className="text-gray-700">Loading map data...</span>
                        </div>
                    </div>
                </div>
            )}

            {/* Legend Container */}
            <div className="absolute top-0 left-0 bg-white p-4 m-4 rounded-lg shadow-lg opacity-90" 
                tabIndex="-1">
                {/* Dot Density Legend */}
                <div className="mt-2">
                    <h3 className="text-sm font-bold mb-2">Heating Fuel Types</h3>
                    <div className="flex flex-col gap-2">
                        {Object.values(fuelTypes).map(fuel => (
                            <div key={fuel.label} className="flex items-center">
                                <div className="w-4 h-4 mr-2 rounded-full" style={{ backgroundColor: fuel.color }}></div>
                                <span className="text-xs">{fuel.label} (1 dot = {householdsPerDot(fuel).toLocaleString('en-US')} households)</span>
                            </div>
                        ))}
                    </div>
                </div>
            </div>

            {/* Predominant Fuel Legend - Show only when showing patterns */}
            {showPredominantFuelLegend && (
                <div className="absolute bottom-10 left-4 bg-white p-3 rounded-md shadow-md z-10">
                    <div className="flex justify-between items-center mb-2">
                        <h3 className="text-sm font-bold">Predominant Heating Fuel</h3>
                        <button 
                            onClick={() => {
                                setShowPredominantFuelLegend(false);
                                // Also turn off the spatial clusters when closing the legend
                                onSpatialClustersToggle(false);
                            }}
                            className="p-1.5 rounded-full hover:bg-gray-100 transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-offset-1 focus:ring-blue-500 ml-6"
                            aria-label="Close predominant fuel legend"
                            title="Close"
                        >
                            <X 
                                className="text-gray-500 hover:text-gray-700" 
                                size={22} 
                                weight="bold"
                            />
                        </button>
                    </div>
                    <div className="flex flex-col gap-2">
                        {PREDOMINANT_FUEL_LEGEND_ITEMS.map(item => (
                            <div key={item.label} className="flex items-center">
                                <div className="w-4 h-4 mr-2" style={{ backgroundColor: item.color }}></div>
                                <span className="text-xs">{item.label}</span>
                            </div>
                        ))}
                    </div>
                </div>
            )}
            {/* Rural/Non-Rural Legend - Show only when showing counties */}
            {showRuralLegend && (
                <div className="absolute bottom-10 left-4 bg-white p-3 rounded-md shadow-md z-10">
                    <div className="flex justify-between items-center mb-2">
                        <h3 className="text-sm font-bold">County Type</h3>
                        <button 
                            onClick={() => {
                                setShowRuralLegend(false);
                                // Also turn off the spatial clusters when closing the legend
                                onSpatialClustersToggle(false);
                            }}
                            className="p-1.5 rounded-full hover:bg-gray-100 transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-offset-1 focus:ring-blue-500 ml-6"
                            aria-label="Close county type legend"
                            title="Close"
                        >
                            <X 
                                className="text-gray-500 hover:text-gray-700" 
                                size={22} 
                                weight="bold"
                            />
                        </button>
                    </div>
                    <div className="flex flex-col gap-2">
                        {COUNTY_TYPE_LEGEND_ITEMS.map(item => (
                            <div key={item.label} className="flex items-center">
                                <div className="w-4 h-4 mr-2" style={{ backgroundColor: item.color }}></div>
                                <span className="text-xs">{item.label}</span>
                            </div>
                        ))}
                    </div>
                </div>
            )}
        </div>
    );
};

export default DotDensityMap;