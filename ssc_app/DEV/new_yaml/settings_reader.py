"""

"""

import sys
from pathlib import Path
import yaml
from pprint import pprint


# class PipelineSpec(BaseModel):
#   spec_name: str
#   file_path_str: str
#   file_path: Optional[Path] = None
#   file_extension: Optional[str] = None
#   new_cols: list[tuple[str, str]]
#   split_cols: list[tuple[str, str]]
#   drop_cols: list[str]
#   ideal_order: list[str]

#   @model_validator(mode="after")
#   def compute_file_path(self) -> "PipelineSpec":
#       if self.file_path_str and not self.file_path:
#           self.file_path = Path(self.file_path_str)
#       return self


# def load_spec_from_file(yaml_path_str: str) -> dict:
#     """Loads and formats a YAML file into a validated PipelineSpec model."""
#     yaml_path = Path(yaml_path_str)
#     if not yaml_path.exists():
#         raise FileNotFoundError(f"Configuration file not found at: {yaml_path}")
#     raw_data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
#     return raw_data


def load_specs_from_directory(dir_path_str: str) -> list[dict]:
    """Loads and returns the data from all .yaml files in the specified directory."""
    dir_path = Path(dir_path_str)
    if not dir_path.exists() or not dir_path.is_dir():
        raise NotADirectoryError(f"Directory not found or invalid at: {dir_path}")

    yaml_data_list = []

    # Iterate through all files ending with .yaml in the directory
    for yaml_path in sorted(dir_path.glob("*.yaml")):
        # print(f">>>>{yaml_path}")
        raw_data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        if raw_data is not None:  # Skip empty files
            yaml_data_list.append(raw_data)

    return yaml_data_list


def create_settings(raw_list: list[dict]) -> list[dict]:
    patterns = []
    for raw in raw_list:
        pattern_name = raw["pattern"]["name"]

        gui = raw["pattern"]["gui"]
        diagnostic_columns = gui["diagnostic_columns"]
        gui_column_count = gui["column_count"]
        nav_position = gui["nav_position"]
        help_position = gui["help_position"]
        column_info = []
        fields_to_clear = []
        required_fields = []
        must_validate = []
        validation_skip_fieldname = ""
        ensure_these_cols_have_unique_values = []
        auto_submit_form_field_name = ""
        for (
            row_span,
            col_span,
            start_row,
            start_col,
            widget_type,
            name,
            title,
            specs,
            )  in gui["column_info"]:
            column_info.append([row_span, col_span, start_row, start_col, widget_type, name, title])
            for spec in specs:
                match spec:
                    case "clear":
                        fields_to_clear.append(name)
                    case "req":
                        required_fields.append(name)
                    case "validate":
                        must_validate.append(name)
                    case "skip":
                        validation_skip_fieldname = name
                    case "unique":
                        ensure_these_cols_have_unique_values.append(name)
                    case "submit":
                        auto_submit_form_field_name = name
        settings = raw["settings"]
        settings["column_info"] = column_info
        settings["title"] = pattern_name
        settings["auto_submit_form_field_name"] = auto_submit_form_field_name
        settings["required_fields"] = required_fields

        validation = raw["validation"]
        validation["validation_skip_filename"] = validation_skip_fieldname

        combos = raw["combos"]
        files = raw["files"]
        nav = raw["nav"]

        patterns.append({
            "pattern_name": pattern_name,
            "diagnostic_columns": diagnostic_columns,
            "settings": settings,
            "validation": validation,
            "combos": combos,
            "files": files,
            "nav": nav,
        })
    return patterns








if __name__ == "__main__":
    # settings_file_str = "./dev/new_yaml/ac_defaults_new.yaml"
    settings_dir_str = "./dev/new_yaml/"
    config_spec: list[dict] = []

    # try:
    #     # Load your global settings schema from the static YAML location
    #     config_spec = load_specs_from_directory(settings_dir_str)
    #     config_spec = create_settings(config_spec)
    # except SystemExit:
    #     # Catch standard sys.exit(0) steps so they don't print as pipeline execution failures
    #     pass
    # except Exception as e:
    #     print(f"Failed to open yaml settings file: {e}")
    #     sys.exit(1)
    config_spec = load_specs_from_directory(settings_dir_str)
    config_spec = create_settings(config_spec)
    pprint(config_spec)