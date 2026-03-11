# India Options Strategist Backtester

A professional-grade options backtesting application for Indian markets, featuring support for common intraday and positional strategies with high-fidelity margin and slippage modelling.

## 🚀 Quick Start with Docker

The easiest way to run the application is using Docker.

1. **Clone the repository**:
   ```bash
   git clone <repository_url>
   cd options_backtester
   ```

2. **Configure Environment Variables**:
   Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and add your Zerodha Kite API credentials:
   - `KITE_API_KEY`: Your API key.
   - `KITE_API_SECRET`: Your API secret.
   - `KITE_ACCESS_TOKEN`: Your access token (valid for 24 hours).

3. **Build and Start**:
   ```bash
   docker-compose up --build -d
   ```

4. **Access the App**:
   Open your browser and navigate to `http://localhost:8501`.

## 🛠️ Local Installation (Development)

If you prefer to run the application natively:

1. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

2. **Run the Application**:
   ```bash
   streamlit run app/main.py
   ```

## 🌟 Key Features

- **Multi-Strategy Support**: Intraday Short Straddle (9:20) and Positional Iron Condor.
- **Hierarchical Reporting**: Detailed trade logs with strategy-level summary rows (`[n] SUMMARY`).
- **MTM Metrics**: Real-time tracking of Min MTM and Max MTM for every trade and session.
- **Flexible Data Providers**: Supports Dummy Data Generator and Zerodha Kite Connect integration.
- **Precision Calculator**: Accurate margin estimation using NSE/NFO lot sizes.
- **Security**: Masked Zerodha API Keys and Secrets in the UI.

## 📁 Project Structure

- `app/`: Streamlit UI and application logic.
- `engine/`: Core backtesting engine, margin, and slippage modules.
- `data/`: Data loaders, instrument masters, and local SQLite databases.
- `strategies/`: Strategy implementation classes (Straddle, Iron Condor).
- `scripts/`: Research and utility scripts for Zerodha integration.
- `tests/`: Automated regression and unit tests.

## 🔒 Security

All Zerodha credentials are encrypted or masked in the UI. Ensure your `.env` file is **never** committed to version control by keeping it in `.gitignore`.

## 📄 License

MIT
