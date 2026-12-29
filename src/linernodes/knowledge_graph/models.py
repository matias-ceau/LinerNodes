import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class EntityType(Enum):
    """Core entity types in the music knowledge graph."""

    ALBUM = "album"
    ARTIST = "artist"
    PERSON = "person"
    GENRE = "genre"
    LABEL = "label"
    RECORDING = "recording"
    WORK = "work"
    RELEASE_GROUP = "release_group"
    MEDIUM = "medium"


class RelationshipType(Enum):
    """Relationship types between entities."""

    # Album relationships
    PERFORMED_BY = "performed_by"
    PRODUCED_BY = "produced_by"
    RECORDED_AT = "recorded_at"
    RELEASED_BY = "released_by"
    HAS_GENRE = "has_genre"
    CONTAINS_RECORDING = "contains_recording"

    # Artist relationships
    MEMBER_OF = "member_of"
    CONTRIBUTOR = "contributor"
    RECOMMENDED_BY = "recommended_by"
    COLLABORATED_WITH = "collaborated_with"
    INFLUENCED_BY = "influenced_by"
    TAUGHT_BY = "taught_by"  # student -> teacher
    SIMILAR_TO = "similar_to"

    # Genre relationships
    SUBGENRE_OF = "subgenre_of"
    RELATED_TO = "related_to"

    # Work relationships
    COMPOSITION_OF = "composition_of"
    ARRANGEMENT_OF = "arrangement_of"
    COVER_OF = "cover_of"
    INCLUDES_WORK = "includes_work"  # album -> tune played on it

    # Release group relationships
    EDITION_OF = "edition_of"  # album -> release group


@dataclass
class BaseEntity:
    """Base class for all knowledge graph entities."""

    id: str | None
    entity_type: EntityType
    name: str
    mbid: str | None = None  # MusicBrainz ID
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())


@dataclass
class Album(BaseEntity):
    """Central entity representing an album/release (physical medium equivalent)."""

    artist_credit: str = ""
    release_date: datetime | None = None
    label: str | None = None
    catalog_number: str | None = None
    barcode: str | None = None
    country: str | None = None
    status: str = "Official"  # Official, Promotion, Bootleg, etc.
    packaging: str | None = None  # CD, Vinyl, Digital, etc.
    total_tracks: int = 0
    total_length: int | None = None  # in seconds
    genres: list[str] = field(default_factory=list)
    recordings: list[str] = field(default_factory=list)

    def __post_init__(self):
        super().__post_init__()
        self.entity_type = EntityType.ALBUM


@dataclass
class Artist(BaseEntity):
    """Artist/band entity."""

    sort_name: str = ""
    disambiguation: str = ""
    artist_type: str = "Person"  # Person, Group, Orchestra, Choir, Character, Other
    gender: str | None = None
    country: str | None = None
    begin_date: datetime | None = None
    end_date: datetime | None = None
    ended: bool = False

    def __post_init__(self):
        super().__post_init__()
        self.entity_type = EntityType.ARTIST


@dataclass
class Genre(BaseEntity):
    """Genre/style entity."""

    description: str = ""
    parent_genres: list[str] = field(default_factory=list)
    child_genres: list[str] = field(default_factory=list)

    def __post_init__(self):
        super().__post_init__()
        self.entity_type = EntityType.GENRE


@dataclass
class Recording(BaseEntity):
    """Individual recording/track entity."""

    length: int | None = None  # in milliseconds
    disambiguation: str = ""
    video: bool = False
    file_path: str | None = None
    track_number: int | None = None
    disc_number: int | None = None
    album_id: str | None = None

    def __post_init__(self):
        super().__post_init__()
        self.entity_type = EntityType.RECORDING


@dataclass
class Person(BaseEntity):
    """Individual person (musician, producer, etc.)."""

    birth_date: datetime | None = None
    death_date: datetime | None = None
    gender: str | None = None
    country: str | None = None
    instruments: list[str] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)

    def __post_init__(self):
        super().__post_init__()
        self.entity_type = EntityType.PERSON


@dataclass
class Label(BaseEntity):
    """Record label entity."""

    label_code: str | None = None
    country: str | None = None
    begin_date: datetime | None = None
    end_date: datetime | None = None
    label_type: str = "Original Production"

    def __post_init__(self):
        super().__post_init__()
        self.entity_type = EntityType.LABEL


@dataclass
class Relationship:
    """Relationship between two entities."""

    id: str | None
    source_id: str
    target_id: str
    relationship_type: RelationshipType
    attributes: dict[str, Any] = field(default_factory=dict)
    begin_date: datetime | None = None
    end_date: datetime | None = None
    created_at: datetime = field(default_factory=datetime.now)
    role: str = ""
    origin: str = "manual"
    reference: str = ""  # album or note supporting the link

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())


class EntityFactory:
    """Factory for creating entities with proper validation."""

    @staticmethod
    def _coerce_entity_type(value: object | None, default_et: EntityType) -> EntityType:
        """
        Accept either an EntityType or a string; return a valid EntityType.
        Falls back to default_et for None or invalid strings.
        """
        if isinstance(value, EntityType):
            return value
        if isinstance(value, str):
            try:
                return EntityType(value)
            except Exception:
                return default_et
        return default_et

    @staticmethod
    def create_album(name: str, **kwargs) -> Album:
        """Create a new Album entity."""
        entity_type_val: object | None = kwargs.pop("entity_type", None)
        entity_type = EntityFactory._coerce_entity_type(
            entity_type_val, EntityType.ALBUM
        )
        return Album(
            id=kwargs.pop("id", None), name=name, entity_type=entity_type, **kwargs
        )

    @staticmethod
    def create_artist(name: str, **kwargs) -> Artist:
        """Create a new Artist entity."""
        entity_type_val: object | None = kwargs.pop("entity_type", None)
        entity_type = EntityFactory._coerce_entity_type(
            entity_type_val, EntityType.ARTIST
        )
        return Artist(
            id=kwargs.pop("id", None),
            name=name,
            sort_name=kwargs.pop("sort_name", name),
            entity_type=entity_type,
            **kwargs,
        )

    @staticmethod
    def create_genre(name: str, **kwargs) -> Genre:
        """Create a new Genre entity."""
        entity_type_val: object | None = kwargs.pop("entity_type", None)
        entity_type = EntityFactory._coerce_entity_type(
            entity_type_val, EntityType.GENRE
        )
        return Genre(
            id=kwargs.pop("id", None), name=name, entity_type=entity_type, **kwargs
        )

    @staticmethod
    def create_recording(name: str, **kwargs) -> Recording:
        """Create a new Recording entity."""
        entity_type_val: object | None = kwargs.pop("entity_type", None)
        entity_type = EntityFactory._coerce_entity_type(
            entity_type_val, EntityType.RECORDING
        )
        return Recording(
            id=kwargs.pop("id", None), name=name, entity_type=entity_type, **kwargs
        )

    @staticmethod
    def create_person(name: str, **kwargs) -> Person:
        """Create a new Person entity."""
        entity_type_val: object | None = kwargs.pop("entity_type", None)
        entity_type = EntityFactory._coerce_entity_type(
            entity_type_val, EntityType.PERSON
        )
        return Person(
            id=kwargs.pop("id", None), name=name, entity_type=entity_type, **kwargs
        )

    @staticmethod
    def create_label(name: str, **kwargs) -> Label:
        """Create a new Label entity."""
        entity_type_val: object | None = kwargs.pop("entity_type", None)
        entity_type = EntityFactory._coerce_entity_type(
            entity_type_val, EntityType.LABEL
        )
        return Label(
            id=kwargs.pop("id", None), name=name, entity_type=entity_type, **kwargs
        )
