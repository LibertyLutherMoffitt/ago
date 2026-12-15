use std::collections::HashMap;
use std::rc::Rc;

// This enum is the heart of the stdlib. Every variable, parameter, and
// return value in the transpiled Ago code will be of this type.
#[derive(Debug, Clone, PartialEq, Default)]
pub enum AgoType {
    Int(i128), // Updated to i128 as per clarification
    Float(f64),
    Bool(bool),
    String(String),
    IntList(Vec<i128>), // Updated to i128
    FloatList(Vec<f64>),
    BoolList(Vec<bool>),
    StringList(Vec<String>),
    // Boxed: keeps AgoType at 32 bytes (HashMap alone is 48)
    Struct(Box<HashMap<String, AgoType>>),
    ListAny(Vec<AgoType>), // For lists of mixed types
    Range(Box<AgoRange>),
    #[default]
    Null, // Representing Ago's 'inanis'
}

// Type aliases for clarity
pub type AgoInt = i128;
pub type AgoFloat = f64;
pub type AgoBool = bool;
pub type AgoString = String;
pub type AgoIntList = Vec<AgoInt>;
pub type AgoFloatList = Vec<AgoFloat>;
pub type AgoBoolList = Vec<AgoBool>;
pub type AgoStringList = Vec<AgoString>;
pub type AgoStruct = HashMap<String, AgoType>;
pub type AgoListAny = Vec<AgoType>;
// Use Rc instead of Box so lambdas can be cloned for recursive functions
pub type AgoLambda = Rc<dyn Fn(&[AgoType]) -> AgoType>;

/// A variable shared between a scope and the lambdas that capture it.
pub type AgoCell = Rc<std::cell::RefCell<AgoType>>;

#[inline]
#[track_caller]
pub fn cell_new(value: AgoType) -> AgoCell {
    Rc::new(std::cell::RefCell::new(value))
}

/// The cell's current value (a copy: no borrow outlives the call).
#[inline]
#[track_caller]
pub fn cell_get(cell: &AgoCell) -> AgoType {
    cell.borrow().clone()
}

#[inline]
#[track_caller]
pub fn cell_set(cell: &AgoCell, value: AgoType) {
    *cell.borrow_mut() = value;
}

#[derive(Debug, Clone, PartialEq)]
pub struct AgoRange {
    pub start: AgoInt,
    pub end: AgoInt,
    pub inclusive: bool,
}

// An enum to represent the target type for casting
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)] // Add derive for common traits
pub enum TargetType {
    Int,
    Float,
    Bool,
    String,
    IntList,
    FloatList,
    BoolList,
    StringList,
    Struct,
    ListAny,
    Range,
    Null,
    Any, // For generic/dynamic typing - returns value as-is
}

pub struct FileStruct {
    pub filename: AgoString,
    pub content: AgoString,
    pub filesize: AgoInt,
}

impl AgoType {
    /// Builds a `Range` value (ranges are boxed to keep `AgoType` small).
    #[inline]
    #[track_caller]
    pub fn range(r: AgoRange) -> AgoType {
        AgoType::Range(Box::new(r))
    }
}
