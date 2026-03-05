import os
import logging
import numpy as np
import pandas as pd
from sklearn.neighbors import BallTree
from typing import Dict, List, Optional, Union

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class DuplicateChecker:
    EARTH_RADIUS_M = 6371000.0  # Earth radius in meters as requested
    THRESHOLD_M = 3.0           # Duplicate threshold distance

    def __init__(self, data_source: str = 'existing_locations.csv'):
        """
        Initialize the DuplicateChecker with a data_source.
        Pre-builds the scikit-learn BallTree index for O(1) queries.
        """
        self.data_source = data_source
        self.df = pd.DataFrame(columns=['id', 'lat', 'lon'])
        self.tree = None
        
        self._load_data()
        self._build_tree()

    def _load_data(self):
        """Loads data from the CSV file if it exists."""
        if os.path.exists(self.data_source):
            try:
                self.df = pd.read_csv(self.data_source)
                logger.info(f"Loaded {len(self.df)} records from {self.data_source}.")
            except Exception as e:
                logger.error(f"Error loading data from {self.data_source}: {e}")
                self.df = pd.DataFrame(columns=['id', 'lat', 'lon'])
        else:
            logger.info(f"Data source '{self.data_source}' does not exist. Starting with an empty dataset.")

    def _build_tree(self):
        """Builds the BallTree using the 'haversine' metric. Coordinates must be in radians."""
        if not self.df.empty:
            # Convert latitude and longitude to radians
            lat_rad = np.deg2rad(self.df['lat'].to_numpy())
            lon_rad = np.deg2rad(self.df['lon'].to_numpy())
            coords = np.column_stack((lat_rad, lon_rad))
            
            # Build the BallTree
            self.tree = BallTree(coords, metric='haversine')
            logger.info("BallTree index built successfully.")
        else:
            self.tree = None
            logger.info("Dataset is empty. BallTree not built.")

    def _validate_coordinates(self, lat: float, lon: float) -> bool:
        """Validates that latitude and longitude are within Earth's bounds."""
        if not (-90.0 <= lat <= 90.0):
            logger.error(f"Invalid latitude: {lat}. Must be between -90 and 90.")
            return False
        if not (-180.0 <= lon <= 180.0):
            logger.error(f"Invalid longitude: {lon}. Must be between -180 and 180.")
            return False
        return True

    def check_duplicate(self, new_lat: float, new_lon: float) -> dict:
        """
        Check if a new point is a duplicate of any existing point.
        Returns:
            dict: {'is_duplicate': bool, 'closest_distance_m': float, 'matching_ids': list[int]}
        """
        result = {
            'is_duplicate': False,
            'closest_distance_m': None,
            'matching_ids': []
        }

        # Validate inputs
        if not self._validate_coordinates(new_lat, new_lon):
            raise ValueError(f"Invalid coordinates provided: lat={new_lat}, lon={new_lon}")

        # Edge case: Empty dataset
        if self.tree is None or self.df.empty:
            logger.info("Dataset is empty. No duplicates possible.")
            return result

        new_lat_rad = np.deg2rad(new_lat)
        new_lon_rad = np.deg2rad(new_lon)
        query_point = np.array([[new_lat_rad, new_lon_rad]])

        # 1. Query the closest point to get closest_distance_m
        # k=1 ensures we just get the nearest neighbor
        dist, ind = self.tree.query(query_point, k=1)
        closest_distance_m = dist[0][0] * self.EARTH_RADIUS_M
        
        # We round slightly to prevent floating point inaccuracies making exactly 3m flag
        # e.g., 2.9999999999999m vs 3.0m
        closest_distance_m = round(closest_distance_m, 6)
        result['closest_distance_m'] = closest_distance_m

        # Edge case: Exactly 3m should NOT flag, so strictly less than THRESHOLD_M
        if closest_distance_m < self.THRESHOLD_M:
            result['is_duplicate'] = True
            
            # 2. We already know it's a duplicate. Find ALL matching IDs within the radius.
            # query_radius uses <= r under the hood. 
            radius_rad = self.THRESHOLD_M / self.EARTH_RADIUS_M
            inds, dists = self.tree.query_radius(query_point, r=radius_rad, return_distance=True)
            
            # Filter strictly < 3m to handle "Exactly 3m (no flag)" requirement
            distances_in_meters = dists[0] * self.EARTH_RADIUS_M
            strict_matches_mask = np.round(distances_in_meters, 6) < self.THRESHOLD_M
            valid_inds = inds[0][strict_matches_mask]
            
            result['matching_ids'] = self.df.iloc[valid_inds]['id'].tolist()
            
            logger.info(f"Duplicate found! Distance: {closest_distance_m:.2f}m. Matching IDs: {result['matching_ids']}")
        else:
            logger.info(f"No duplicate found. Closest distance: {closest_distance_m:.2f}m.")

        return result

    # Alias check to check_duplicate for ease of use
    def check(self, new_lat: float, new_lon: float) -> dict:
        return self.check_duplicate(new_lat, new_lon)

    def add_record(self, new_id: Union[int, str], new_lat: float, new_lon: float, save: bool = True) -> bool:
        """
        Check for duplicates, and if none exist, append the valid new record.
        Saves the updated dataset to CSV and rebuilds the tree index.
        """
        try:
            check_result = self.check(new_lat, new_lon)
        except ValueError as e:
            logger.error(f"Cannot add record. {e}")
            return False

        if check_result['is_duplicate']:
            logger.warning(f"Record {new_id} is a duplicate. Insertion skipped.")
            return False
            
        # Append new location
        new_row = pd.DataFrame([{'id': new_id, 'lat': new_lat, 'lon': new_lon}])
        
        # Using concat as append is deprecated in newer Pandas versions
        if not self.df.empty:
            self.df = pd.concat([self.df, new_row], ignore_index=True)
        else:
            self.df = new_row
            
        logger.info(f"Added new record ID={new_id} at ({new_lat}, {new_lon}).")

        # Persistence
        if save:
            self.save()
            
        # Re-build BallTree after insertion
        # Note: If dataset grows huge (>100k), rebuilding every time might be slow,
        # and batch inserts would be preferred. For ~10k it's virtually instant.
        self._build_tree()
        return True

    def save(self):
        """Saves current DataFrame completely back to CSV."""
        try:
            self.df.to_csv(self.data_source, index=False)
            logger.info(f"Saved {len(self.df)} records to '{self.data_source}'.")
        except Exception as e:
            logger.error(f"Failed to save data to '{self.data_source}': {e}")

# Sample CSV generator for testing
def generate_sample_csv(filename: str = 'existing_locations.csv', num_rows: int = 10000):
    """Generates a sample dataset with given row length centered around Delhi."""
    logger.info(f"Generating {num_rows} sample locations...")
    np.random.seed(42)
    # Delhi bounds approximately
    base_lat, base_lon = 28.429269, 77.079337
    # adding random noise approx +/- 0.05 degrees (~5.5km)
    lats = base_lat + np.random.uniform(-0.05, 0.05, num_rows)
    lons = base_lon + np.random.uniform(-0.05, 0.05, num_rows)
    ids = np.arange(1, num_rows + 1)
    
    df = pd.DataFrame({'id': ids, 'lat': lats, 'lon': lons})
    df.to_csv(filename, index=False)
    logger.info(f"Sample data generated and saved to '{filename}'.")


if __name__ == '__main__':
    # ==========================================
    # Example Usage Showcase
    # ==========================================
    test_file = 'existing_locations.csv'
    
    # Generate 10k random rows if doesn't exist
    if not os.path.exists(test_file):
        generate_sample_csv(test_file, 10000)

    print("\n--- Initializing Checker ---")
    checker = DuplicateChecker(test_file)

    # Example 1: Check a new point very close to our base points
    # Let's say we check if it's a duplicate. If not append.
    test_lat, test_lon = 28.429269397881168, 77.07933769176807
    new_id = 99999
    
    print(f"\n--- Checking New Location 1: lat={test_lat}, lon={test_lon} ---")
    result = checker.check(new_lat=test_lat, new_lon=test_lon)
    if result['is_duplicate']:
        print(f"FLAG: Duplicate! Closest distance: {result['closest_distance_m']}m. Matching IDs: {result['matching_ids']}")
    else:
        print("FLAG: Not a duplicate. Adding location...")
        checker.add_record(new_id=new_id, new_lat=test_lat, new_lon=test_lon)

    # Example 2: Check the exact SAME location we just handled (should be a definitive duplicate)
    print(f"\n--- Checking New Location 2 (Exact Same) ---")
    result2 = checker.check(new_lat=test_lat, new_lon=test_lon)
    if result2['is_duplicate']:
        print(f"FLAG: Duplicate! Closest distance: {result2['closest_distance_m']}m. It correctly matched: {result2['matching_ids']}")

    # Example 3: Edge Case -> Invalid data (-90..90, -180..180)
    print("\n--- Edge Case: Checking Invalid Location ---")
    try:
        checker.check(new_lat=100.0, new_lon=0.0) # Invalid Lat
    except ValueError as e:
        print(f"Successfully caught error for invalid coordinates: {e}")
        
    # Example 4: Edge Case -> Test with an Empty Checker
    print("\n--- Edge Case: Empty Dataset Checking ---")
    empty_csv_path = 'empty_test.csv'
    if os.path.exists(empty_csv_path):
        os.remove(empty_csv_path)
        
    empty_checker = DuplicateChecker(empty_csv_path)
    res_empty = empty_checker.check(new_lat=test_lat, new_lon=test_lon)
    print(f"Result for empty database: {res_empty}")
    
    # We remove the empty test csv to clean up
    if os.path.exists(empty_csv_path):
        os.remove(empty_csv_path)
