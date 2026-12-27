"""CLI - Command Line Interface for LinerNodes.

This module provides a comprehensive command-line interface with rich formatting,
progress indicators, and intuitive command organization for all LinerNodes operations.

## Command Structure

The CLI is organized into logical command groups:

### `config` - Configuration Management
- `config info` - Show configuration sources and current values
- `config get <section> [key]` - Retrieve configuration values
- `config set <section> <key> <value>` - Set configuration values
- `config validate` - Validate current configuration
- `config init-dev` - Generate development configuration template

### `database` - Database Operations
- `database info` - Show database statistics and information
- `database search <query>` - Search tracks, albums, and artists
- `database export <format>` - Export database to JSON, CSV, or Markdown
- `database optimize` - Optimize database performance

### `sources` - Music Source Management
- `sources status` - Show status of all configured sources
- `sources scan-all` - Scan all sources for music tracks
- `sources import-all` - Import tracks from all sources into database
- `sources sync <source>` - Synchronize specific source

### `player` - Music Playback Control
- `player play` - Start or resume playbook
- `player pause` - Pause playback
- `player stop` - Stop playback
- `player next` - Skip to next track
- `player prev` - Skip to previous track
- `player current` - Show detailed current track information
- `player volume <level>` - Set volume (0-100)
- `player playlist` - Show current playlist
- `player add <file>` - Add track to playlist
- `player clear` - Clear current playlist

### `mpd` - MPD Server Management
- `mpd setup` - Configure and setup MPD
- `mpd status` - Check MPD connection status
- `restart-mpd` - Restart the custom MPD instance
- `generate-config` - Generate custom MPD configuration

### `interface` - Launch User Interfaces
- `interface web [--port PORT]` - Launch web interface
- `interface tui` - Launch terminal interface
- `interface graph [--port PORT]` - Launch graph explorer
- `interface mcp [--host HOST] [--port PORT]` - Launch MCP server

## Design Features

### Rich Output Formatting
The CLI uses the Rich library for enhanced output:
- **Colored Tables**: Structured data display with syntax highlighting
- **Progress Bars**: Real-time progress tracking for long operations
- **Status Indicators**: Clear success/error/warning messages
- **Formatted Text**: Markdown-style formatting in terminal

### Interactive Elements
- **Confirmation Prompts**: For destructive operations
- **Progress Tracking**: For import/export operations
- **Real-time Updates**: For player status and database operations
- **Error Recovery**: Helpful suggestions for common issues

### Error Handling
Comprehensive error handling with:
- **Detailed Error Messages**: Clear explanation of what went wrong
- **Suggested Actions**: Recommendations for fixing issues
- **Graceful Failures**: Partial success reporting for batch operations
- **Debug Information**: Optional verbose output for troubleshooting

## Usage Examples

```bash
# Configuration
linernodes config set mpd music_dir /path/to/music
linernodes config info

# Database operations
linernodes database search "jazz piano"
linernodes database export json music_collection.json
linernodes database optimize --vacuum

# Source management
linernodes sources scan-all
linernodes sources import-all
linernodes sources status

# Player control
linernodes player play
linernodes player current
linernodes player volume 75

# Interface launching
linernodes interface web --port 8080
linernodes interface graph
```

## Output Formats

### Tables
Structured data displayed in formatted tables:
    ```
    +--------------------------+
    | Entity Type    Count     |
    +--------------------------+
    | Artists          123     |
    | Albums           456     |
    | Tracks         4,567     |
    +--------------------------+
    ```

### Progress Indicators
Real-time progress for long-running operations:
    ```
    Scanning sources... 1,234 tracks found
    ============================100% Complete
     Imported 1,234 tracks successfully
    ```

### Status Messages
Clear success/error/warning indicators:
    ```
    Connected to MPD successfully
    Some tracks could not be imported
    Failed to connect to database
    ```

## Configuration Integration

The CLI respects all configuration sources:
- Environment variables override config files
- Development config (`.linernodes.cfg`) for local testing
- User config (`~/.config/linernodes/`) for persistent settings
- Command-line options override configuration

    ```bash
    # Environment override
    LINERNODES_MPD_HOST=remote.server linernodes player status

    # Config file override
    echo "[mpd]\nhost=local.server" > .linernodes.cfg
    linernodes player status
    ```

## Development Features

### Debug Mode
Verbose output for development and troubleshooting:
    ```bash
    linernodes --debug database search jazz
    ```

### Development Configuration
Quick setup for development environments:
    ```bash
    linernodes config init-dev
    # Generates .linernodes.cfg with development defaults
    ```

### Testing Support
Commands support testing scenarios:
- Mock database connections
- Dry-run operations
- Isolated test environments

## Extension Points

The CLI is designed for easy extension:

### Custom Commands
    ```python
    import click
    from linernodes.cli.commands import cli

    @cli.command()
    def custom_command():
        \"\"\"Custom command implementation.\"\"\"
        click.echo("Custom functionality")
    ```

### Plugin Architecture
Future support for CLI plugins:
- Third-party command additions
- Custom output formatters
- Integration with external tools
- Workflow automation commands

## Performance

- **Fast Startup**: Minimal import overhead
- **Lazy Loading**: Commands load dependencies on demand
- **Efficient Operations**: Optimized database queries
- **Progress Tracking**: User feedback for long operations
- **Resource Management**: Proper cleanup and connection handling
"""

from .commands import cli

__all__ = ["cli"]
