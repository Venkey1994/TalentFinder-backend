"""merge_multiple_heads_0123

Revision ID: 2756d10676c4
Revises: f8a9b2c3d4e5, add_candidate_email_items, create_user_perms
Create Date: 2026-01-23 04:06:35.061087

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '2756d10676c4'
down_revision: Union[str, None] = ('f8a9b2c3d4e5', 'add_candidate_email_items', 'create_user_perms')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

"""merge_multiple_heads_0123                                                                              
                                                                                                        
Revision ID: 2756d10676c4                                                                                 
Revises: f8a9b2c3d4e5, add_candidate_email_items, create_user_perms                                       
Create Date: 2026-01-23 04:06:35.061087                                                                   
                                                                                                        
"""                                                                                                       
from typing import Sequence, Union                                                                        
                                                                                                        
from alembic import op                                                                                    
import sqlalchemy as sa                                                                                   
                                                                                                        
                                                                                                        
# revision identifiers, used by Alembic.                                                                  
revision: str = '2756d10676c4'                                                                            
down_revision: Union[str, None] = ('f8a9b2c3d4e5', 'add_candidate_email_items', 'create_user_perms')      
branch_labels: Union[str, Sequence[str], None] = None                                                     
depends_on: Union[str, Sequence[str], None] = None                                                        
                                                                                                        
                                                                                                        
def upgrade() -> None:                                                                                    
    pass                                                                                                  
                                                                                                        
                                                                                                        
def downgrade() -> None:                                                                                  
    pass