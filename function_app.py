import azure.functions as func
import logging
import os
import requests
import pandas as pd
import pyodbc

# Initialize the FunctionApp instance
app = func.FunctionApp()

# Define the Timer Trigger
# Schedule: "0 */5 * * * *" means: at the 0th second of every 5th minute.
@app.function_name(name="ScrapeTrainData")
@app.timer_trigger(schedule="0 */5 * * * *", arg_name="mytimer", run_on_startup=False)
def ScrapeTrainData(mytimer: func.TimerRequest) -> None: # Takes TimerRequest, returns None
    
    # Timer functions run automatically, no need to check for a request object.
    logging.info('Python Timer trigger function initiated data scraping.')

    # 1. GET CONNECTION STRING (from local.settings.json or Azure App Settings)
    sql_conn_str = os.environ.get('SqlConnectionString')
    if not sql_conn_str:
        logging.error("SqlConnectionString not found in environment variables.")
        return 

    # 2. FETCH DATA FROM iRAIL API (Example: Gent-Sint-Pieters)
   
    IRAIL_API_URL = "https://api.irail.be/liveboard/?station=Gent-Sint-Pieters&format=json"
  
    try:
        response = requests.get(IRAIL_API_URL)
        response.raise_for_status() 
        data = response.json()
    except Exception as e:
        logging.error(f"Error fetching data from iRail: {e}")
        return

    # 3. NORMALIZE DATA using Pandas
    try:
        departure_list = data.get('departures', {}).get('departure', [])
        df = pd.json_normalize(departure_list)

        # Select and rename columns
        df = df[['station', 'platform', 'delay', 'time', 'vehicle']]
        df.columns = ['StationName', 'Platform', 'DelaySeconds', 'ScheduledTime', 'Vehicle']
        
        # Convert Unix timestamp to datetime
        df['ScheduledTime'] = pd.to_datetime(df['ScheduledTime'], unit='s')
        
    except Exception as e:
        logging.error(f"Error normalizing data: {e}")
        return

    # 4. CONNECT AND WRITE TO AZURE SQL
    try:
        cnxn = pyodbc.connect(sql_conn_str)
        cursor = cnxn.cursor()

        # A) Create Table (Run this once, then comment out)
        # Once the table is created on the first successful run, you can comment 
        # out this entire block (starting from the first cursor.execute until cnxn.commit())
        cursor.execute("""
            IF OBJECT_ID('iRailLiveboard', 'U') IS NULL
            CREATE TABLE iRailLiveboard (
                ID INT PRIMARY KEY IDENTITY(1,1),
                StationName VARCHAR(100),
                Platform VARCHAR(10),
                DelaySeconds INT,
                ScheduledTime DATETIME,
                Vehicle VARCHAR(50),
                FetchTimestamp DATETIME DEFAULT GETDATE()
            )
        """)
        cnxn.commit()

        # B) Insert Data
        insert_sql = "INSERT INTO iRailLiveboard (StationName, Platform, DelaySeconds, ScheduledTime, Vehicle) VALUES (?, ?, ?, ?, ?)"
        
        for index, row in df.iterrows():
            delay_int = int(row['DelaySeconds']) if pd.notna(row['DelaySeconds']) else 0
            cursor.execute(insert_sql, 
                           row['StationName'], 
                           row['Platform'], 
                           delay_int, 
                           row['ScheduledTime'], 
                           row['Vehicle'])

        cnxn.commit()
        cursor.close()
        cnxn.close()

        logging.info(f"Success: Scraped {len(df)} departures and inserted into Azure SQL.")

    except Exception as e:
        logging.error(f"SQL Database Error: {e}")
        return # Fail gracefully