import React, { useState, useEffect, useRef } from 'react';
import '../App.css';
import DotDensityMap from './DotDensityMap';
import Chatbot from './Chatbot';
import { logSessionEnd } from '../utils/logger';
import { APP_CONFIG } from '../config/appConfig';

function TaskPage2() {
  const [currentDataset, setCurrentDataset] = useState('gas');
  const [showSpatialClusters, setShowSpatialClusters] = useState(false);
  const [interactionFocus, setInteractionFocus] = useState('none'); // 'none', 'map', or 'chat'
  const [showingCounties, setShowingCounties] = useState(false);
  const [announcement, setAnnouncement] = useState('');
  const [mapLegend, setMapLegend] = useState(null);

  const API_URL = process.env.REACT_APP_API_URL || 'http://localhost:5000';

  const handleDatasetChange = (dataset) => {
    setCurrentDataset(dataset);
  };

  const [patternViewRequest, setPatternViewRequest] = useState(0);

  const handlePatternQuestion = (show) => {
    setShowSpatialClusters(show);
    if (show) setPatternViewRequest(n => n + 1);
  };

  const [focus, setFocus] = useState({
    type: null,     
    states: [],        
    county: null,      
    city: null,        
    highlightOnly: false
  });

  function handleFocusChange(newFocus) {
    setFocus(newFocus);
  }
  const handleShowingCountiesChange = (showing) => {
    setShowingCounties(showing);
  };

  useEffect(() => {
    const globalHandler = (e) => {
      // Handle Ctrl+M to toggle between map and chat focus
      if (e.ctrlKey && e.key.toLowerCase() === 'm') {
        e.preventDefault();
        // First, remove focus from any active element
        if (document.activeElement) {
          document.activeElement.blur();
        }
        // Toggle between map and chat
        setInteractionFocus(prev => {
          if (prev === 'map') return 'chat';
          if (prev === 'chat') return 'map';
          return 'map'; // If 'none', default to map
        });
      }
    };
    window.addEventListener('keydown', globalHandler);
    return () => window.removeEventListener('keydown', globalHandler);
  }, []);

  // Read the latest focus in the mode effect without re-running it on every focus change
  const focusRef = useRef(focus);
  focusRef.current = focus;

  // Announce the interaction mode only when it changes
  useEffect(() => {
    const currentFocus = focusRef.current;
    if (interactionFocus === 'chat') {
      if (currentFocus.type === 'state') {
        setAnnouncement(
          `Chat interaction enabled. Map focused on ${currentFocus.states[0]}.`
        );
      } else {
        setAnnouncement(`Chat interaction enabled. Type a question to ask ${APP_CONFIG.name}.`);
      }
    } else if (interactionFocus === 'map') {
      if (currentFocus.county && currentFocus.states?.length > 0) {
        setAnnouncement(
          `Map interaction enabled. Focused on ${currentFocus.county} county in ${currentFocus.states[0]}.`
        );
      } else if (currentFocus.states?.length > 0) {
        setAnnouncement(
          `Map interaction enabled. Focused on ${currentFocus.states[0]} state.`
        );
      } else {
        setAnnouncement('Map interaction enabled. Press Tab to move onto the map.');
      }
    }
  }, [interactionFocus]);

  // Announce when arrow-key navigation reaches the edge of the map
  useEffect(() => {
    if (interactionFocus !== 'map' || !focus.noNeighbor) return;
    if (focus.county) {
      setAnnouncement(`There is no county ${focus.noNeighbor} of ${focus.county}`);
    } else {
      setAnnouncement(`There is no state ${focus.noNeighbor} of ${focus.states[0]}`);
    }
  }, [interactionFocus, focus]);
    

  useEffect(() => {
    // Set the initial dataset to 'gas' for Task2
    setCurrentDataset('gas');
    
    // Log session end when the component unmounts
    return () => {
      logSessionEnd();
    };
  }, []);

  return (
    <div className="flex h-screen w-screen overflow-hidden" role="presentation">
      <div className="w-2/3 h-full relative" role="presentation">
        <DotDensityMap
          focus={focus}
          onFocusChange={handleFocusChange}
          onAnnounce={(msg) => setAnnouncement(msg)}
          dataset={currentDataset}
          showSpatialClusters={showSpatialClusters}
          onSpatialClustersToggle={setShowSpatialClusters}
          onDatasetChange={handleDatasetChange}
          apiUrl={API_URL}
          isMapInteractive={interactionFocus === 'map'}
          onMapClick={() => setInteractionFocus('map')}
          showingCounties={showingCounties}
          onShowingCountiesChange={handleShowingCountiesChange}
          onLegendChange={setMapLegend}
          patternViewRequest={patternViewRequest}
        />
        <div    
        role="status"
        aria-live="assertive"
        aria-atomic="true"
        className="absolute bottom-4 left-1/2 -translate-x-1/2 bg-white p-4 rounded-lg shadow-lg"
        >
          {announcement}
        </div>
      </div>
      <div className="w-1/3 h-full" role="presentation">
        <Chatbot
          focus={focus}
          onFocusChange={handleFocusChange}
          onAnnounce={(msg) => setAnnouncement(msg)}
          dataset={currentDataset}
          onPatternQuestion={handlePatternQuestion}
          apiUrl={API_URL}
          isInputFocused={interactionFocus === 'chat'}
          onInputClick={() => setInteractionFocus('chat')}
          isTask2Page={true}
          showingCounties={showingCounties}
          mapLegend={mapLegend}
        />
      </div>
    </div>
  );
}

export default TaskPage2;