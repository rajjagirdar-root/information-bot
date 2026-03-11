# information-bot

A lightweight Python-based information bot that answers questions using a structured knowledge base. Designed for simplicity, extensibility, and ease of deployment.

## Features

- **Natural language query handling** – accepts free-text questions and returns relevant answers
- **Pluggable knowledge base** – easily extend or replace the built-in knowledge base with your own data
- **Text processing utilities** – tokenisation, normalisation, and relevance scoring built in
- **Environment-based configuration** – all secrets and settings live in `.env`, never in code
- **Test coverage** – pytest-based tests for core modules

## Installation

### Prerequisites

- Python 3.9+
- `pip` or a virtual-environment manager of your choice

### Steps

```bash
# Clone the repository
git clone https://github.com/rajjagirdar-root/information-bot.git
cd information-bot

# Create and activate a virtual environment
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Copy the example environment file and fill in your values
cp .env.example .env
```

## Usage

### Interactive mode

```bash
python main.py
```

The bot enters an interactive prompt. Type your question and press **Enter**; type `exit` or `quit` to close.

### Single query

```bash
python main.py --query "What is Python?"
```

### Programmatic use

```python
from bot import InformationBot

bot = InformationBot()
result = bot.answer("What is machine learning?")
print(result["answer"])
print(result["confidence"])
```

## Configuration

All configuration is read from environment variables (or a `.env` file in the project root).

| Variable | Default | Description |
|---|---|---|
| `BOT_NAME` | `InfoBot` | Display name used in prompts |
| `MAX_RESULTS` | `3` | Maximum number of answers returned per query |
| `CONFIDENCE_THRESHOLD` | `0.3` | Minimum relevance score to include a result |
| `LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `KNOWLEDGE_BASE_PATH` | *(built-in)* | Path to a custom JSON knowledge base file |

See `.env.example` for a ready-to-copy template.

## Project Structure

```
information-bot/
├── main.py              # CLI entry point
├── bot.py               # Core bot logic
├── knowledge_base.py    # Knowledge base loader and querying
├── utils.py             # Text processing and formatting helpers
├── requirements.txt     # Python dependencies
├── .env.example         # Example environment variables
├── tests/
│   ├── test_bot.py
│   ├── test_knowledge_base.py
│   └── test_utils.py
└── README.md
```

## Contributing

Contributions are welcome! Please follow these steps:

1. Fork the repository and create a feature branch (`git checkout -b feature/my-feature`)
2. Make your changes with clear, focused commits
3. Ensure all tests pass (`pytest`)
4. Open a pull request against `main` with a clear description of your changes

Please keep PRs focused – one feature or fix per PR makes review much faster.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
