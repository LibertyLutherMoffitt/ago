pub mod casting;
pub mod collections;
pub mod functions;
pub mod iterators;
pub mod operators;
pub mod types;

// Re-export everything for easy importing
pub use collections::{
    get, get_field, get_at, put_at, inseri, put, removium, set, set_field, validate_list, validate_list_type,
};
pub use functions::{
    aequalam, apertu, audies, dici, exei, flush_stdout, scribi, species, OutputGuard,
};
pub use iterators::{into_iter, AgoIter};
pub use casting::{conform, conform_mut, conform_ref, fits};
pub use operators::{
    add, add_assign, add_assign_as, and, idiv, imod, int_range, bitwise_and, bitwise_or, bitwise_xor, contains, divide, elvis, greater_equal,
    greater_than, less_equal, less_than, modulo, multiply, not, or, slice, sliceto, subtract,
    unary_minus, unary_plus,
};
pub use types::{AgoBool, AgoFloat, AgoInt, AgoLambda, AgoRange, AgoString, AgoType, TargetType};
// Note: casting is done via AgoType::as_type(TargetType::X)
