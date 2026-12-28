
from app import app, initialize_database

# Initialize Neon database when the Vercel function starts
initialize_database()
