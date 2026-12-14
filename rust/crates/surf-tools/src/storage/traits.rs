//! MemoryBackend trait for all storage backends.

use openjarvis_core::{SurfError, RetrievalResult};
use serde_json::Value;

pub trait MemoryBackend: Send + Sync {
    fn backend_id(&self) -> &str;
    fn store(
        &self,
        content: &str,
        source: &str,
        metadata: Option<&Value>,
    ) -> Result<String, SurfError>;
    fn retrieve(
        &self,
        query: &str,
        top_k: usize,
    ) -> Result<Vec<RetrievalResult>, SurfError>;
    fn delete(&self, doc_id: &str) -> Result<bool, SurfError>;
    fn clear(&self) -> Result<(), SurfError>;
    fn count(&self) -> Result<usize, SurfError>;
}
