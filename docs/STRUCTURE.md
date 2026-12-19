# Project Structure

```text
Images-Deduplicator/
├── assets/                         # Static assets (icons, images, etc.)
│   └── icons/                      # Application icons
│   └── styles/                     # Style sheets and themes
│
├── cache/                          # Cache directory for temporary files
│   ├── image_hashes.db             # SQLite cache of image hashes
│   └── ml_embeddings.db            # SQLite cache of ML embeddings
│
├── config/                         # Configuration files
│   └── settings.json               # User settings and preferences
│
├── docs/                           # Documentation
│   ├── api.md                      # API reference
│   ├── CHANGELOG.md                # Project changelog
│   ├── DEVELOPMENT.md              # Developer guide
│   ├── MIGRATION.md                # Pillow to Wand migration guide
│   ├── PREREQUISITES.md            # Development environment setup
│   ├── README.md                   # Main documentation
│   ├── ROADMAP.md                  # Development roadmap
│   ├── SECURITY.md                 # Security policy
│   ├── STRUCTURE.md                # This file (project structure)
│   ├── USER_GUIDE.md               # End-user guide
│   ├── ML.md                       # ML similarity detection docs
│   ├── WAND.md                     # Wand features + limits
│   └── IMAGES/                     # Docs images + screenshots
│
├── logs/                           # Application logs
│   └── app.log                     # Main application log file
│
├── script/                         # Main application source code
│   ├── __init__.py                 # Package initialization
│   ├── about.py                    # About dialog implementation
│   ├── cache_db.py                 # SQLite-backed cache store
│   ├── empty_trash.py              # Trash management functionality
│   ├── help.py                     # Help system implementation
│   ├── image_dialog_preview.py     # Image preview dialog
│   ├── language_manager.py         # Internationalization support
│   ├── log_viewer.py               # Log viewer interface
│   ├── logger.py                   # Logging configuration
│   ├── menu.py                     # Application menu implementation
│   ├── ml_detector.py              # ML similarity detection (PyTorch)
│   ├── settings_dialog.py          # Settings dialog
│   ├── sponsor.py                  # Sponsorship information
│   ├── styles.py                   # UI styling and theming
│   ├── translations.py             # Translation strings
│   ├── undo_manager.py             # Undo/Redo functionality
│   ├── update_preview.py           # Preview update functionality
│   ├── updates.py                  # Update checking and management
│   ├── version.py                  # Version information
│   └── workers.py                  # Background workers
│
├── setup/                          # Build and installation
│   ├── setup.py                    # Installation script
│   └── requirements.txt            # Python dependencies
│
├── tests/                          # Test files
│   ├── __init__.py
│   ├── conftest.py                 # Pytest configuration
│   ├── test_file_operations.py     # File operations and undo tests
│   ├── test_ml_detector.py         # ML + format support tests
│   ├── test_update_preview.py      # Update preview tests
│   └── test_workers_wand.py        # Wand image processing tests
│
├── .gitignore                      # Git ignore rules
├── README.md                       # Project README
└── requirements.txt                # Main project dependencies

## Directory Descriptions

- **assets/**: Contains all static resources like icons and stylesheets
- **cache/**: Stores temporary data and cached information
- **config/**: Holds configuration files and user settings
- **docs/**: Project documentation and related files
- **logs/**: Application log files
- **script/**: Main source code of the application
- **setup/**: Build and installation related files
- **tests/**: Automated tests for the application

## Key Files

- `script/__main__.py`: Application entry point
- `script/UI.py`: Main user interface implementation
- `script/workers.py`: Background task handlers
- `script/logger.py`: Logging configuration
- `script/translations.py`: Internationalization strings
- `requirements.txt`: Python package dependencies
- `setup.py`: Installation and distribution configuration
