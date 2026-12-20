from dataclasses import dataclass
import yaml
from pprint import pprint

@dataclass
class ColumnInfo:
    number: int
    row_span: int
    col_span: int
    start_row: int
    start_col: int
    widget_type: str
    name: str
    title: str
    traits: list[str]

class Columns:
    def __init__(self, rows):
        self._columns = [
            ColumnInfo(number, *values)
            for number, values in enumerate(rows)
        ]

        self._by_name = {
            col.name: col for col in self._columns
        }

    def __getitem__(self, key):
        if isinstance(key, str):
            return self._by_name[key]
        return self._columns[key]

    def __iter__(self):
        return iter(self._columns)

    def __len__(self):
        return len(self._columns)


def read_yaml(file_name:str):
    with open(file_name, encoding="utf-8") as f:
        return yaml.safe_load(f)


column_info = {}
config = read_yaml("art_cats.yaml")
column_info = Columns(config["pattern"]["gui"]["column_info"])

print("Columns:")
for col in column_info:
    print(col.number, col.name, col.title)

required_fields = [
    col.name for col in column_info
    if "req" in col.traits
]

clear_on_new = [
    col.name for col in column_info
    if "clear" in col.traits
]

print(f"{required_fields=}\n")
print(f"{clear_on_new=}\n")
pprint(column_info._columns)
pprint(column_info._by_name)
